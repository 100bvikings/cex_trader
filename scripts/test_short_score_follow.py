#!/usr/bin/env python3
"""打分跟空：对称做多 alert_follow。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.futures_signals import (
    check_short_exhaustion,
    compute_short_follow_score,
    note_pump_for_short,
    short_exhaustion_enabled,
    short_pump_track_enabled,
    short_score_follow_enabled,
)


def test_default_config_enables_score_follow() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    short = (
        cfg.get("trading", {})
        .get("futures_paper", {})
        .get("open_triggers", {})
        .get("short", {})
    )
    modes = set(short.get("modes") or [])
    assert "alert_follow" in modes
    assert "technical" in modes
    assert "exhaustion" in modes
    assert short_score_follow_enabled(cfg) is True
    assert short_pump_track_enabled(cfg) is True
    assert short_exhaustion_enabled(cfg) is True
    assert float(short.get("min_score", 0)) >= 60
    assert float(short.get("pullback_pct", 0)) > 0


def test_compute_short_follow_score() -> None:
    s, d = compute_short_follow_score(
        pump_score=78, pullback_pct=6, pullback_need=6, rsi=72, bear_pattern=True
    )
    assert s >= 70
    assert d["bear_pattern"] is True
    s0, _ = compute_short_follow_score(
        pump_score=78, pullback_pct=3, pullback_need=6
    )
    assert s0 == 0


def test_score_follow_opens_when_above_min() -> None:
    config = {
        "trading": {
            "futures_paper": {
                "open_triggers": {
                    "short": {
                        "enabled": True,
                        "modes": ["alert_follow", "technical"],
                        "pump_alert_types": ["PUMP_USDT_M"],
                        "pump_lookback_hours": 12,
                        "min_pump_score": 60,
                        "min_score": 70,
                        "pullback_pct": 6,
                    }
                }
            }
        }
    }
    store: dict = {}
    t0 = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    note_pump_for_short(
        store,
        symbol="PUMPUSDT",
        price=100,
        score=78,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        config=config,
    )
    # 回撤不足
    assert (
        check_short_exhaustion(
            store, symbol="PUMPUSDT", price=97, now=t0 + timedelta(minutes=30), config=config
        )
        is None
    )
    # 回撤达标 + 泵分足够 → 开空
    intent = check_short_exhaustion(
        store,
        symbol="PUMPUSDT",
        price=93.5,
        now=t0 + timedelta(hours=1),
        config=config,
        rsi=70,
        bear_pattern=True,
    )
    assert intent is not None
    assert intent.side == "SHORT"
    assert intent.alert_type == "SHORT_SCORE_FOLLOW"
    assert intent.score >= 70


def test_score_follow_blocks_low_score() -> None:
    config = {
        "trading": {
            "futures_paper": {
                "open_triggers": {
                    "short": {
                        "enabled": True,
                        "modes": ["alert_follow"],
                        "pump_alert_types": ["PUMP_USDT_M"],
                        "pump_lookback_hours": 12,
                        "min_pump_score": 50,
                        "min_score": 85,
                        "pullback_pct": 6,
                    }
                }
            }
        }
    }
    store: dict = {}
    t0 = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    note_pump_for_short(
        store,
        symbol="WEAKUSDT",
        price=100,
        score=60,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        config=config,
    )
    intent = check_short_exhaustion(
        store,
        symbol="WEAKUSDT",
        price=93,
        now=t0 + timedelta(hours=1),
        config=config,
        rsi=50,
    )
    assert intent is None
    assert "WEAKUSDT" in store  # 未消耗候选


def main() -> None:
    test_default_config_enables_score_follow()
    test_compute_short_follow_score()
    test_score_follow_opens_when_above_min()
    test_score_follow_blocks_low_score()
    print("test_short_score_follow: OK")


if __name__ == "__main__":
    main()
