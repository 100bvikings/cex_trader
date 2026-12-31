#!/usr/bin/env python3
"""告警跟多：做多 4h 口径 + 慢涨中段；激进模式不得降低开仓分。"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.aggressive import apply_aggressive_mode
from core.futures_signals import should_open_long_on_alert
from core.models import Candle
from core.trend_context import alert_follow_long_ok, classify_htf_trend, htf_classify_kwargs


def _c(i: int, close: float) -> Candle:
    t0 = 1_700_000_000_000 + i * 14_400_000
    return Candle(
        open_time=t0,
        open=close,
        high=close * 1.002,
        low=close * 0.998,
        close=close,
        volume=1000.0,
        close_time=t0 + 14_399_999,
        quote_volume=1000.0,
        trades=10,
        taker_buy_volume=500.0,
        taker_buy_quote_volume=500.0,
    )


def _series(n: int, start: float, step: float) -> list[Candle]:
    return [_c(i, start + i * step) for i in range(n)]


CFG = {
    "trading": {
        "mtf": {
            "enabled": True,
            "htf_trend_mode": "slope",
            "htf_long_mode": "slope",
            "htf_short_mode": "ma99_side",
            "trend_ma_period": 25,
            "trend_ma_kind": "sma",
            "structure_require_htf_trend": True,
            "block_top_long": False,
        },
        "profit_management": {
            "mid_trend": {
                "enabled": True,
                "min_htf_bars_in_trend": 4,
                "max_extension_from_ma_pct": 8.0,
                "swing_lookback": 24,
                "min_swing_progress_pct": 10,
                "max_swing_progress_pct": 90,
            }
        },
        "futures_paper": {
            "open_triggers": {
                "long": {
                    "enabled": True,
                    "modes": ["alert_follow"],
                    "alert_types": ["PUMP_USDT_M"],
                    "alert_levels": ["A", "S"],
                    "min_score": 88,
                    "entry": {
                        "htf_block_downtrend": True,
                        "require_htf_up": True,
                        "require_mid_trend": False,
                        "min_htf_bars_in_trend": 4,
                    },
                }
            }
        },
    }
}


def test_long_mode_uses_slope_not_default_ma99() -> None:
    up = _series(140, 100.0, 0.4)
    assert classify_htf_trend(up, **htf_classify_kwargs(CFG, side="LONG")) == "UP"
    # 80 根时默认 ma99_side 会退回斜率；跟多必须显式走做多口径
    short = up[-80:]
    assert classify_htf_trend(short) in {"UP", "RANGE", "DOWN"}


def test_alert_follow_requires_slow_uptrend() -> None:
    up = _series(140, 100.0, 0.35)
    # 慢涨后小回撤，落在波段中段而不是尖顶
    peak = 100.0 + 59 * 0.25
    entry = _series(60, 100.0, 0.25) + [_c(60 + i, peak - (i + 1) * 0.04) for i in range(12)]
    ok, why = alert_follow_long_ok(trend_candles=up, entry_candles=entry, config=CFG)
    assert ok, why

    down = _series(140, 160.0, -0.35)
    ok, why = alert_follow_long_ok(trend_candles=down, entry_candles=entry, config=CFG)
    assert not ok
    assert "禁告警跟多" in why or "禁结构做多" in why or "下跌" in why


def test_alert_follow_blocks_fresh_spike() -> None:
    # 长期下行后最后几根急拉：4h 斜率尚未形成慢涨
    base = _series(120, 140.0, -0.25)
    spike = [_c(120 + i, base[-1].close + (i + 1) * 5.0) for i in range(3)]
    candles = base + spike
    ok, why = alert_follow_long_ok(
        trend_candles=candles, entry_candles=candles[-40:], config=CFG
    )
    assert not ok, why


def test_aggressive_does_not_lower_live_long_min_score() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    live = apply_aggressive_mode(
        {**cfg, "aggressive_mode": {**cfg.get("aggressive_mode", {}), "enabled": True}}
    )
    long_trig = live["trading"]["futures_paper"]["open_triggers"]["long"]
    assert float(long_trig["min_score"]) >= 88
    # 短线簿关闭 4h 慢涨确认；激进模式仍不得降低开仓分
    assert long_trig["entry"]["require_htf_up"] is False
    assert int(long_trig["entry"]["min_htf_bars_in_trend"]) == 0
    assert str(cfg["runtime"]["buy_alert_kline_interval"]) == "5m"
    assert should_open_long_on_alert(
        live, alert_type="PUMP_USDT_M", alert_level="A", score=86.9
    ) is False
    assert should_open_long_on_alert(
        live, alert_type="PUMP_USDT_M", alert_level="A", score=88.0
    ) is True


if __name__ == "__main__":
    test_long_mode_uses_slope_not_default_ma99()
    test_alert_follow_requires_slow_uptrend()
    test_alert_follow_blocks_fresh_spike()
    test_aggressive_does_not_lower_live_long_min_score()
    print("ok")
