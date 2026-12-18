#!/usr/bin/env python3
"""4h MA99 定趋势 + 1h 穿三均线开仓。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.futures_strategy import evaluate_futures_technical, intents_from_technical
from core.indicators import detect_triple_ma_cross_down, detect_triple_ma_cross_up, ma_line
from core.models import Candle
from core.trend_context import classify_htf_trend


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


def _series(prices: list[float], start_t: int = 0) -> list[Candle]:
    out: list[Candle] = []
    for i, px in enumerate(prices):
        out.append(_c(px, px * 1.002, px * 0.998, px, t=start_t + i))
    return out


CFG = {
    "trading": {
        "mtf": {
            "enabled": True,
            "htf_trend_mode": "ma99_side",
            "trend_ma_period": 99,
            "structure_require_htf_trend": True,
            "block_top_long": False,
            "block_bottom_short": False,
        },
        "profit_management": {"mid_trend": {"enabled": False}},
        "futures_paper": {
            "technical": {
                "enabled": True,
                "require_ma_and_pattern": True,
                "min_confluence": 3.5,
                "min_confluence_short": 3.5,
                "min_signal_count": 2,
                "min_signal_count_short": 2,
                # 单测放宽穿线参数
                "patterns": {
                    "enabled": True,
                    "active": ["long_upper_shadow", "long_lower_shadow", "shooting_star", "hammer"],
                },
                "ma": {
                    "enabled": True,
                    "kind": "sma",
                    "triple_periods": [7, 25, 99],
                    "triple_cross_long": True,
                    "triple_cross_short": True,
                    "triple_cross_min_break_pct": 0.1,
                    "triple_cross_max_stack_pct": 5.0,
                    "pullback_long": False,
                    "breakdown_short": False,
                    "ma25_hold_ma99_long": False,
                    "ma25_reject_ma99_short": False,
                    "golden_cross_long": False,
                    "death_cross_short": False,
                },
                "fibonacci": {"enabled": False},
                "rsi": {"enabled": False},
                "volume": {"enabled": False},
            },
            "risk": {"ma_invalidation": {"enabled": False}},
        },
        "scalp_reversal": {"enabled": False},
    },
    "scoring": {
        "dimensions": {
            "technical": {
                "patterns": {
                    "active": ["long_upper_shadow", "long_lower_shadow", "shooting_star", "hammer"],
                    "scores": {
                        "long_upper_shadow": -10,
                        "long_lower_shadow": 10,
                        "shooting_star": -12,
                        "hammer": 12,
                    },
                    "params": {},
                }
            }
        }
    },
}


def test_ma99_side_trend() -> None:
    # 缓慢下跌序列：价在 MA99 下 → DOWN
    dn = []
    for i in range(120):
        px = 150.0 - i * 0.4
        dn.append(_c(px, px + 0.2, px - 0.3, px - 0.1, t=i))
    assert classify_htf_trend(dn, mode="ma99_side") == "DOWN"
    # 稳步上行：价在 MA99 上且 99 向上 → UP
    up = []
    for i in range(120):
        px = 80.0 + i * 0.35
        up.append(_c(px, px + 0.3, px - 0.2, px + 0.2, t=i))
    assert classify_htf_trend(up, mode="ma99_side") == "UP"


def test_triple_cross_detect() -> None:
    # 构造：前段在均线上方，最后一根跌穿三线
    base = [100.0 + (i % 3) * 0.1 for i in range(120)]
    cs = _series(base)
    closes = np.array([c.close for c in cs], dtype=float)
    m7 = float(ma_line(closes, 7)[-1])
    m25 = float(ma_line(closes, 25)[-1])
    m99 = float(ma_line(closes, 99)[-1])
    top = max(m7, m25, m99)
    bot = min(m7, m25, m99)
    # 前收抬到最高线上方；今收明确跌破最低线（三线间距通常很小）
    cs[-2] = _c(top + 1.0, top + 1.2, top + 0.8, top + 1.0, t=cs[-2].open_time)
    cs[-1] = _c(top + 0.5, top + 0.6, bot - 2.0, bot - 1.5, t=cs[-1].open_time)
    hit = detect_triple_ma_cross_down(cs, min_break_pct=0.1, max_stack_pct=5.0)
    assert hit is not None
    assert hit["direction"] == "down"

    # 多头：前收在最低线下方，今收站上最高线
    cs2 = _series(base)
    closes2 = np.array([c.close for c in cs2], dtype=float)
    m7 = float(ma_line(closes2, 7)[-1])
    m25 = float(ma_line(closes2, 25)[-1])
    m99 = float(ma_line(closes2, 99)[-1])
    top = max(m7, m25, m99)
    bot = min(m7, m25, m99)
    cs2[-2] = _c(bot - 1.0, bot - 0.5, bot - 1.2, bot - 0.8, t=cs2[-2].open_time)
    cs2[-1] = _c(bot - 0.5, top + 2.0, bot - 0.6, top + 1.5, t=cs2[-1].open_time)
    hit_up = detect_triple_ma_cross_up(cs2, min_break_pct=0.1, max_stack_pct=5.0)
    assert hit_up is not None
    assert hit_up["direction"] == "up"


def test_short_intent_needs_4h_down_and_pattern() -> None:
    base = [100.0 + (i % 3) * 0.05 for i in range(120)]
    entry = _series(base)
    closes = np.array([c.close for c in entry], dtype=float)
    m7 = float(ma_line(closes, 7)[-1])
    m25 = float(ma_line(closes, 25)[-1])
    m99 = float(ma_line(closes, 99)[-1])
    top = max(m7, m25, m99)
    bot = min(m7, m25, m99)
    entry[-2] = _c(top + 1.0, top + 1.2, top + 0.8, top + 1.0, t=entry[-2].open_time)
    # 长上影看跌 + 收在三线之下（上影占全幅≥60%，实体≤35%）
    entry[-1] = _c(bot - 1.0, top + 4.0, bot - 1.3, bot - 1.15, t=entry[-1].open_time)

    # 4h 压在 MA99 下
    htf = _series([100.0] * 110 + [94.0, 93.5, 93.0])
    ev = evaluate_futures_technical(entry, CFG, trend_candles=htf)
    assert any("穿三均线向下" in h.detail for h in ev.short_hits)

    intents = intents_from_technical(entry, CFG, symbol="BTCUSDT", trend_candles=htf)
    assert intents and intents[0].side == "SHORT"

    # 4h 在 MA99 上则禁空
    htf_up = _series([100.0] * 110 + [104.0, 105.0, 106.0])
    intents_blocked = intents_from_technical(
        entry, CFG, symbol="BTCUSDT", trend_candles=htf_up
    )
    assert not any(i.side == "SHORT" and i.style == "structure" for i in intents_blocked)


def main() -> None:
    test_ma99_side_trend()
    test_triple_cross_detect()
    test_short_intent_needs_4h_down_and_pattern()
    print("test_ma99_triple_cross: OK")


if __name__ == "__main__":
    main()
