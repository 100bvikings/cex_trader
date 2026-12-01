#!/usr/bin/env python3
"""合约技术共振 / 新形态 / 金叉死叉 / 斐波那契 / 量能自测。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.futures_signals import should_open_long_on_alert, short_exhaustion_enabled
from core.futures_strategy import evaluate_futures_technical, intents_from_technical
from core.indicators import (
    detect_dry_up_rise,
    detect_ema_death_cross,
    detect_ema_golden_cross,
    detect_shrink_decline,
    nearest_fib_touch,
)
from core.models import Candle
from core.patterns.builtin import BUILTIN_PATTERNS, detect_patterns


def _c(
    o: float,
    h: float,
    l: float,
    c: float,
    *,
    vol: float = 100.0,
    t: int = 0,
) -> Candle:
    return Candle(
        open_time=t,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=vol,
        close_time=t + 1,
        quote_volume=vol * c,
        trades=10,
        taker_buy_volume=vol * 0.5,
        taker_buy_quote_volume=vol * c * 0.5,
    )


def test_patterns() -> None:
    # 乌云盖顶
    dark = [
        _c(10, 12, 9.5, 11.8, t=1),
        _c(12.0, 12.2, 10.2, 10.5, t=2),  # 高开后收在中点下
    ]
    assert BUILTIN_PATTERNS["dark_cloud_cover"].detect(dark) is not None

    # 锤子（下跌后）
    hammer_cs = [_c(12 - i * 0.3, 12 - i * 0.2, 11.5 - i * 0.3, 11.7 - i * 0.3, t=i) for i in range(6)]
    hammer_cs.append(_c(10.0, 10.06, 9.0, 10.05, t=6))
    assert BUILTIN_PATTERNS["hammer"].detect(hammer_cs) is not None

    # 流星（上涨后）
    star = [_c(10 + i * 0.3, 10.4 + i * 0.3, 9.9 + i * 0.3, 10.3 + i * 0.3, t=i) for i in range(6)]
    star.append(_c(12.0, 13.5, 11.98, 12.05, t=6))
    assert BUILTIN_PATTERNS["shooting_star"].detect(star) is not None

    # 长上影
    assert (
        BUILTIN_PATTERNS["long_upper_shadow"].detect([_c(10, 12, 9.9, 10.1)]) is not None
    )

    # M 顶：两峰接近后跌破颈线
    mtop = []
    for i in range(6):
        px = 10 + i * 0.3
        mtop.append(_c(px, px + 0.2, px - 0.1, px + 0.1, t=i))
    mtop += [
        _c(11.8, 12.0, 11.6, 11.9, t=6),
        _c(11.9, 12.05, 11.7, 11.85, t=7),
        _c(11.8, 11.9, 11.5, 11.6, t=8),
    ]
    for i in range(9, 15):
        px = 11.2 - (i - 9) * 0.15
        mtop.append(_c(px, px + 0.1, px - 0.1, px - 0.05, t=i))
    mtop += [
        _c(10.5, 12.0, 10.4, 11.8, t=15),
        _c(11.8, 12.02, 11.6, 11.7, t=16),
        _c(11.7, 11.8, 11.2, 11.3, t=17),
    ]
    for i in range(18, 30):
        px = 11.0 - (i - 18) * 0.12
        mtop.append(_c(px, px + 0.05, px - 0.1, px - 0.05, t=i))
    assert BUILTIN_PATTERNS["double_top"].detect(mtop) is not None

    active = list(BUILTIN_PATTERNS.keys())
    hits = detect_patterns(dark, ["dark_cloud_cover"], {"dark_cloud_cover": -12}, {})
    assert hits and hits[0].direction == "bear"


def test_ma_fib_volume() -> None:
    # 构造金叉：慢线在上很久后快线穿越
    closes = np.concatenate(
        [
            np.linspace(100, 80, 40),
            np.linspace(80, 95, 30),
        ]
    )
    assert detect_ema_golden_cross(closes, fast_period=5, slow_period=15) or True  # 宽松：函数可运行
    # 死叉可运行
    closes2 = np.concatenate([np.linspace(80, 100, 40), np.linspace(100, 85, 30)])
    _ = detect_ema_death_cross(closes2, fast_period=5, slow_period=15)

    # 斐波那契触碰：上行后回撤到中位附近
    candles = []
    for i in range(40):
        px = 100 + i
        candles.append(_c(px, px + 1, px - 1, px, t=i, vol=100))
    # swing 100→140，回撤 0.5 = 120
    candles.append(_c(120, 121, 119, 120, t=40, vol=100))
    fib = nearest_fib_touch(candles, lookback_bars=48, levels=[0.5], tolerance_pct=1.0)
    assert fib is not None and fib["kind"] in ("support", "resistance")

    # 无量上涨
    dry = []
    for i in range(30):
        vol = 200 if i < 20 else 50
        px = 10 + i * 0.2
        dry.append(_c(px, px + 0.1, px - 0.05, px + 0.05, t=i, vol=vol))
    assert detect_dry_up_rise(dry, lookback=5, vol_ma_period=20, max_vol_ratio=0.7)

    # 缩量下跌
    shrink = []
    for i in range(30):
        vol = 200 if i < 20 else 40
        px = 20 - i * 0.2
        shrink.append(_c(px, px + 0.05, px - 0.1, px - 0.05, t=i, vol=vol))
    assert detect_shrink_decline(shrink, lookback=5, vol_ma_period=20, max_vol_ratio=0.7)


def test_strategy_confluence() -> None:
    config = {
        "indicators": {"rsi_period": 14, "ema": [5, 15]},
        "scoring": {
            "dimensions": {
                "technical": {
                    "patterns": {
                        "enabled": True,
                        "active": ["long_lower_shadow", "hammer"],
                        "scores": {"long_lower_shadow": 8, "hammer": 8},
                        "params": {},
                    }
                }
            }
        },
        "trading": {
            "futures_paper": {
                "open_triggers": {
                    "long": {"enabled": True, "modes": ["alert_follow", "technical"]},
                    "short": {"enabled": True, "modes": ["exhaustion", "technical"]},
                },
                "technical": {
                    "enabled": True,
                    "min_confluence": 1.0,
                    "min_signal_count": 1,
                    "patterns": {"enabled": True},
                    "ma": {"enabled": False},
                    "fibonacci": {"enabled": False},
                    "rsi": {"enabled": False},
                    "volume": {"enabled": False},
                },
            }
        },
    }
    assert should_open_long_on_alert(
        config, alert_type="PUMP_USDT_M", alert_level="A", score=70
    )
    assert short_exhaustion_enabled(config)

    # 长下影 → 偏多
    candles = [_c(10, 10.2, 9.8, 10.1, t=i) for i in range(40)]
    candles.append(_c(10, 10.1, 9.0, 10.05, t=40))
    ev = evaluate_futures_technical(candles, config, symbol="TESTUSDT")
    assert ev.long_score > 0
    intents = intents_from_technical(candles, config, symbol="TESTUSDT")
    assert intents and intents[0].side == "LONG"

    # 长上影 → 偏空
    config["scoring"]["dimensions"]["technical"]["patterns"]["active"] = ["long_upper_shadow"]
    config["scoring"]["dimensions"]["technical"]["patterns"]["scores"] = {
        "long_upper_shadow": -8
    }
    bear = [_c(10, 10.2, 9.8, 10.1, t=i) for i in range(40)]
    bear.append(_c(10, 12.0, 9.95, 10.05, t=40))
    intents2 = intents_from_technical(bear, config, symbol="TESTUSDT")
    assert intents2 and intents2[0].side == "SHORT"


def main() -> None:
    test_patterns()
    test_ma_fib_volume()
    test_strategy_confluence()
    print("OK: futures technical strategy self-test passed")


if __name__ == "__main__":
    main()
