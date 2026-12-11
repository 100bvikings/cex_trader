"""告警管理与冷却。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from core.models import AlertLevel, AlertSignal

logger = logging.getLogger(__name__)


class AlertManager:
    def __init__(
        self,
        config: dict[str, Any],
        db: Any | None = None,
        *,
        persist_cooldown: bool = True,
    ) -> None:
        alerts_cfg = config.get("alerts", {})
        self.cooldown_minutes = alerts_cfg.get("cooldown_minutes", 30)
        self.debug_log_c = alerts_cfg.get("debug_log_c_level", True)
        self.db = db
        self.persist_cooldown = persist_cooldown
        self._cooldown: dict[str, datetime] = {}
        self._cooldown_path = Path("data/alert_cooldown.json")
        self._debug_path = Path("logs/debug/c_signals.log")
        self._debug_path.parent.mkdir(parents=True, exist_ok=True)
        if persist_cooldown:
            self._load_cooldown()

    def _load_cooldown(self) -> None:
        if self._cooldown_path.exists():
            data = json.loads(self._cooldown_path.read_text())
            self._cooldown = {k: datetime.fromisoformat(v) for k, v in data.items()}

    def update_from_config(self, config: dict[str, Any]) -> None:
        alerts_cfg = config.get("alerts", {})
        self.cooldown_minutes = alerts_cfg.get("cooldown_minutes", 30)
        self.debug_log_c = alerts_cfg.get("debug_log_c_level", True)

    def _save_cooldown(self) -> None:
        self._cooldown_path.parent.mkdir(parents=True, exist_ok=True)
        data = {k: v.isoformat() for k, v in self._cooldown.items()}
        self._cooldown_path.write_text(json.dumps(data, indent=2))

    def _key(self, signal: AlertSignal) -> str:
        # 跨所聚合：同一币种/市场/类型共用冷却，避免多所重复告警与重复开单
        return f"{signal.market.value}:{signal.symbol}:{signal.alert_type}"

    def should_emit(self, signal: AlertSignal) -> bool:
        if signal.level == AlertLevel.C:
            if self.debug_log_c:
                with self._debug_path.open("a") as f:
                    f.write(
                        f"{signal.signal_time.isoformat()} C {signal.symbol} "
                        f"{signal.alert_type} score={signal.score.total}\n"
                    )
            return False

        key = self._key(signal)
        now = signal.signal_time
        last = self._cooldown.get(key)
        if last and now - last < timedelta(minutes=self.cooldown_minutes):
            return False
        self._cooldown[key] = now
        if self.persist_cooldown:
            self._save_cooldown()
        return True

    def log_alert(self, conn: Any, signal: AlertSignal, run_id: str | None = None) -> int:
        if not self.db:
            return 0
        from core.signal_sources import infer_signal_source

        source = str(getattr(signal, "signal_source", "") or "").strip()
        if not source:
            source = infer_signal_source(signal.alert_type)
        return self.db.insert_alert(
            conn,
            {
                "symbol": signal.symbol,
                "market": signal.market.value,
                "alert_type": signal.alert_type,
                "alert_level": signal.level.value,
                "score": signal.score.total,
                "price": signal.price,
                "signal_time": signal.signal_time.isoformat(),
                "message": signal.message,
                "score_breakdown": signal.score.to_dict(),
                "run_id": run_id,
                "exchange": getattr(signal, "exchange", None) or "binance",
                "venues_seen": getattr(signal, "venues_seen", None) or [],
                "signal_source": source,
            },
        )
