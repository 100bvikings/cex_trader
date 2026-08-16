"""Spot + USDT-M 共振检测与合并告警。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any


@dataclass
class PendingPump:
    symbol: str
    market: str
    score: float
    price: float
    signal_time: datetime
    alert_type: str


@dataclass
class ResonanceTracker:
    window_seconds: int = 300
    bonus_score: float = 15
    min_score_each_side: float = 50
    suppress_individual: bool = True
    _pending: dict[str, dict[str, PendingPump]] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> ResonanceTracker:
        rc = config.get("alerts", {}).get("resonance", {})
        return cls(
            window_seconds=rc.get("window_seconds", 300),
            bonus_score=rc.get("bonus_score", 15),
            min_score_each_side=rc.get("min_score_each_side", 50),
            suppress_individual=rc.get("suppress_individual", True),
        )

    def register(self, pump: PendingPump) -> tuple[bool, PendingPump | None]:
        """返回 (suppress_individual, resonance_pump_if_merged)。"""
        base = pump.symbol.replace("USDT", "")
        now = pump.signal_time
        if base not in self._pending:
            self._pending[base] = {}
        self._pending[base][pump.market] = pump
        self._prune(base, now)

        sides = self._pending.get(base, {})
        if "spot" in sides and "usdt_m" in sides:
            sp, fm = sides["spot"], sides["usdt_m"]
            if sp.score >= self.min_score_each_side and fm.score >= self.min_score_each_side:
                dt = abs((sp.signal_time - fm.signal_time).total_seconds())
                if dt <= self.window_seconds:
                    merged = PendingPump(
                        symbol=pump.symbol,
                        market="spot",
                        score=min(100, max(sp.score, fm.score) + self.bonus_score),
                        price=sp.price,
                        signal_time=now,
                        alert_type="RESONANCE",
                    )
                    del self._pending[base]
                    return self.suppress_individual, merged
        return False, None

    def _prune(self, base: str, now: datetime) -> None:
        sides = self._pending.get(base, {})
        cutoff = now - timedelta(seconds=self.window_seconds * 2)
        for m, p in list(sides.items()):
            if p.signal_time < cutoff:
                del sides[m]
        if not sides and base in self._pending:
            del self._pending[base]
