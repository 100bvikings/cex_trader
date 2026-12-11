"""开空：默认含 technical；打分跟空 / 衰竭由 modes 控制；lookback=0 不限时。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from core.futures_signals import (
    check_short_exhaustion,
    note_pump_for_short,
    short_exhaustion_enabled,
    short_score_follow_enabled,
)


ROOT = Path(__file__).resolve().parents[1]


def test_default_config_short_modes() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    short = (
        cfg.get("trading", {})
        .get("futures_paper", {})
        .get("open_triggers", {})
        .get("short", {})
    )
    modes = set(short.get("modes") or [])
    assert "technical" in modes
    # 现默认启用打分跟空 + 衰竭跟踪
    assert "alert_follow" in modes
    assert short_score_follow_enabled(cfg) is True
    assert short_exhaustion_enabled(cfg) is True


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
    assert intent.alert_type == "SHORT_EXHAUSTION"


if __name__ == "__main__":
    test_default_config_short_modes()
    test_exhaustion_lookback_zero_no_time_limit()
    print("ok")
