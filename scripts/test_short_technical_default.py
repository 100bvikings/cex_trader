"""开空默认仅 technical；取消泵后 N 小时回撤时限。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from core.futures_signals import (
    check_short_exhaustion,
    note_pump_for_short,
    short_exhaustion_enabled,
)


ROOT = Path(__file__).resolve().parents[1]


def test_default_config_short_is_technical_only() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    short = (
        cfg.get("trading", {})
        .get("futures_paper", {})
        .get("open_triggers", {})
        .get("short", {})
    )
    modes = set(short.get("modes") or [])
    assert "technical" in modes
    assert "exhaustion" not in modes
    assert short_exhaustion_enabled(cfg) is False


def test_exhaustion_lookback_zero_no_time_limit() -> None:
    config = {
        "trading": {
            "futures_paper": {
                "open_triggers": {
                    "short": {
                        "enabled": True,
                        "modes": ["exhaustion"],
                        "mode": "exhaustion",
                        "pump_alert_types": ["PUMP_USDT_M"],
                        "pump_lookback_hours": 0,
                        "min_pump_score": 50,
                        "pullback_pct": 8,
                    }
                }
            }
        }
    }
    store: dict = {}
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    note_pump_for_short(
        store,
        symbol="ABCUSDT",
        price=100,
        score=70,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        config=config,
    )
    # 超过旧的 6h 窗口仍可触发（lookback=0）
    later = t0 + timedelta(hours=24)
    intent = check_short_exhaustion(
        store, symbol="ABCUSDT", price=90, now=later, config=config
    )
    assert intent is not None and intent.side == "SHORT"


if __name__ == "__main__":
    test_default_config_short_is_technical_only()
    test_exhaustion_lookback_zero_no_time_limit()
    print("ok")
