#!/usr/bin/env python3
"""多周期过滤 + 急跌/急拉快进快出自测。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import Candle
from core.scalp_reversal import detect_exhaustion_short, detect_rebound_long
from core.trend_context import allow_long, allow_short, classify_htf_trend, top_rejection_pattern


def _c(o: float, h: float, l: float, c: float, *, t: int = 0, vol: float = 100.0) -> Candle:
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


CFG = {
    "scoring": {
        "dimensions": {
            "technical": {
                "patterns": {
                    "active": [
                        "hammer",
                        "long_lower_shadow",
                        "shooting_star",
                        "long_upper_shadow",
                        "dark_cloud_cover",
                    ],
                    "scores": {},
                    "params": {},
                }
            }
        }
    },
    "trading": {
        "mtf": {
            "enabled": True,
            "require_htf_align": True,
            "block_top_long": True,
            "block_bottom_short": True,
            "scalp_allow_against_htf": True,
        },
        "scalp_reversal": {
            "enabled": True,
            "rebound_long": {
                "enabled": True,
                "lookback_bars": 6,
                "min_drop_pct": 5,
                "patterns": ["hammer", "long_lower_shadow"],
                "min_lower_shadow_body_ratio": 2.0,
                "max_hold_hours": 4,
                "size_mult": 0.6,
            },
            "exhaustion_short": {
                "enabled": True,
                "lookback_bars": 6,
                "min_rally_pct": 5,
                "patterns": ["shooting_star", "long_upper_shadow", "dark_cloud_cover"],
                "max_hold_hours": 4,
                "size_mult": 0.6,
            },
        },
    },
}


def test_htf_trend() -> None:
    up = []
    for i in range(80):
        px = 100 + i * 0.4
        up.append(_c(px, px + 0.3, px - 0.2, px + 0.2, t=i))
    assert classify_htf_trend(up) == "UP"

    dn = []
    for i in range(80):
        px = 140 - i * 0.4
        dn.append(_c(px, px + 0.2, px - 0.3, px - 0.2, t=i))
    assert classify_htf_trend(dn) == "DOWN"


def test_block_top_long() -> None:
    # 急拉后流星
    cs = []
    for i in range(10):
        px = 10 + i * 0.5
        cs.append(_c(px, px + 0.2, px - 0.1, px + 0.1, t=i))
    cs.append(_c(15.0, 17.0, 14.9, 15.1, t=10))  # 长上影
    assert top_rejection_pattern(cs, CFG) in ("long_upper_shadow", "shooting_star")
    ok, why = allow_long(entry_candles=cs, trend_candles=cs, config=CFG, style="structure")
    assert not ok and "禁多" in why


def test_rebound_hammer() -> None:
    cs = []
    for i in range(12):
        px = 20 - i * 0.6  # 急跌
        cs.append(_c(px, px + 0.1, px - 0.2, px - 0.1, t=i))
    # 锤子：长下影
    last = cs[-1].close
    cs.append(_c(last, last + 0.05, last - 1.8, last + 0.02, t=20))
    intent = detect_rebound_long(cs, CFG, trend_candles=cs)
    assert intent is not None and intent.side == "LONG"
    assert intent.max_hold_hours == 4 and intent.size_mult == 0.6


def test_exhaustion_top() -> None:
    cs = []
    for i in range(12):
        px = 10 + i * 0.6
        cs.append(_c(px, px + 0.2, px - 0.1, px + 0.15, t=i))
    last = cs[-1].close
    cs.append(_c(last, last + 1.8, last - 0.05, last + 0.05, t=20))
    intent = detect_exhaustion_short(cs, CFG, trend_candles=cs)
    assert intent is not None and intent.side == "SHORT"


def test_structure_short_blocked_in_uptrend() -> None:
    up = []
    for i in range(80):
        px = 100 + i * 0.4
        up.append(_c(px, px + 0.3, px - 0.2, px + 0.2, t=i))
    ok, why = allow_short(
        entry_candles=up, trend_candles=up, config=CFG, style="structure"
    )
    assert not ok and "禁结构做空" in why


def main() -> None:
    test_htf_trend()
    test_block_top_long()
    test_rebound_hammer()
    test_exhaustion_top()
    test_structure_short_blocked_in_uptrend()
    print("test_mtf_scalp: OK")


if __name__ == "__main__":
    main()
