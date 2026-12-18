#!/usr/bin/env python3
"""技术入场确认：4h 同向、开仓前 MA 失效拦截、金叉不能单独开仓。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.futures_strategy import entry_blocked_by_ma_invalidation, intents_from_technical
from core.indicators import ma_line, ma_invalidated
from core.models import Candle
from core.trend_context import allow_long, allow_short, classify_htf_trend
import numpy as np


def _c(o, h, l, c, *, vol=100.0, t=0) -> Candle:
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


def _base_config(**extra) -> dict:
    cfg = {
        "indicators": {"rsi_period": 14},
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
            "mtf": {
                "enabled": True,
                "htf_trend_mode": "slope",
                "trend_ma_period": 25,
                "structure_require_htf_trend": True,
                "require_htf_align": True,
                "scalp_allow_against_htf": False,
                "block_top_long": False,
                "block_bottom_short": False,
            },
            "profit_management": {"mid_trend": {"enabled": False}},
            "scalp_reversal": {"enabled": False},
            "futures_paper": {
                "risk": {
                    "ma_invalidation": {
                        "enabled": True,
                        "reject_entry_if_invalid": True,
                        "period": 25,
                        "kind": "sma",
                        "break_tol_pct": 0.3,
                    }
                },
                "technical": {
                    "enabled": True,
                    "require_ma_and_pattern": True,
                    "min_confluence": 2.0,
                    "min_signal_count": 2,
                    "patterns": {"enabled": True},
                    "ma": {
                        "enabled": True,
                        "kind": "sma",
                        "key_period": 25,
                        "pullback_long": True,
                        "breakdown_short": False,
                        "golden_cross_long": True,
                        "death_cross_short": False,
                        "ma25_hold_ma99_long": False,
                    },
                    "fibonacci": {"enabled": False},
                    "rsi": {"enabled": False},
                    "volume": {"enabled": False},
                },
            },
        },
    }
    for k, v in extra.items():
        cfg[k] = v
    return cfg


def test_structure_requires_htf_up() -> None:
    # 4h 下跌序列
    down = [_c(200 - i, 201 - i, 199 - i, 200 - i, t=i) for i in range(80)]
    assert classify_htf_trend(down) == "DOWN"
    ok, why = allow_long(
        entry_candles=down, trend_candles=down, config=_base_config(), style="structure"
    )
    assert not ok and "非上行" in why

    # 4h 上行才允许多
    up = [_c(100 + i * 0.5, 101 + i * 0.5, 99 + i * 0.5, 100.3 + i * 0.5, t=i) for i in range(80)]
    assert classify_htf_trend(up) == "UP"
    ok2, _ = allow_long(
        entry_candles=up, trend_candles=up, config=_base_config(), style="structure"
    )
    assert ok2


def test_entry_blocked_when_ma_already_invalid() -> None:
    cfg = _base_config()
    # 下跌跌破 MA25
    cs = []
    for i in range(80):
        px = 120 - i * 0.4
        cs.append(_c(px, px + 0.2, px - 0.2, px - 0.1, t=i))
    assert ma_invalidated(cs, side="LONG", period=25) is True
    assert entry_blocked_by_ma_invalidation(cs, side="LONG", config=cfg) is True


def test_pullback_long_still_opens_when_htf_up_and_ma_ok() -> None:
    cfg = _base_config()
    # mtf off for synthetic 1h-only series used as both entry+trend
    cfg["trading"]["mtf"]["enabled"] = False
    long_cs = []
    for i in range(110):
        px = 100 + i * 0.35
        long_cs.append(_c(px, px + 0.5, px - 0.3, px + 0.2, t=i, vol=100))
    closes = np.array([c.close for c in long_cs], dtype=float)
    ma25 = float(ma_line(closes, 25)[-1])
    long_cs.append(_c(ma25 + 0.8, ma25 + 0.9, ma25 - 0.2, ma25 + 0.7, t=200, vol=100))
    assert not entry_blocked_by_ma_invalidation(long_cs, side="LONG", config=cfg)
    intents = intents_from_technical(long_cs, cfg, symbol="TESTUSDT", trend_candles=long_cs)
    assert intents and intents[0].side == "LONG" and intents[0].alert_type == "FUT_TECH_LONG"


def test_short_requires_htf_down() -> None:
    up = [_c(100 + i * 0.5, 101 + i * 0.5, 99 + i * 0.5, 100.3 + i * 0.5, t=i) for i in range(80)]
    ok, why = allow_short(
        entry_candles=up, trend_candles=up, config=_base_config(), style="structure"
    )
    assert not ok and "非下行" in why


def main() -> None:
    test_structure_requires_htf_up()
    test_entry_blocked_when_ma_already_invalid()
    test_pullback_long_still_opens_when_htf_up_and_ma_ok()
    test_short_requires_htf_down()
    print("test_tech_entry_confirm: OK")


if __name__ == "__main__":
    main()
