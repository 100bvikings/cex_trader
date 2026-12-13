#!/usr/bin/env python3
"""盈利管理：分批止盈 / 脉冲快盈 / 板块加权 / 对冲意图自测。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import Candle
from core.profit_management import (
    chase_entry_adjustment,
    compute_sector_bias,
    evaluate_breakeven_after_peak,
    evaluate_core_trend_exit,
    evaluate_ladder_take_profit,
    evaluate_profit_actions,
    evaluate_spike_scalp,
    evaluate_stale_entry_exit,
    hedge_intent_for_spot_buy,
    sector_of_symbol,
    sector_score_bonus,
)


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
    "indicators": {"rsi_period": 14},
    "scoring": {"dimensions": {"technical": {"patterns": {"active": [], "scores": {}, "params": {}}}}},
    "trading": {
        "profit_management": {
            "spot": {
                "stop_loss_pct": 8,
                "take_profit_ladder": {
                    "enabled": True,
                    "levels": [
                        {"pnl_pct": 12, "close_pct": 30},
                        {"pnl_pct": 25, "close_pct": 30},
                    ],
                },
                "core_exit_require_ma_and_pattern": True,
                "core_exit_min_pnl_pct": -1,
                "core_ma_period": 25,
                "core_ma_kind": "sma",
                "spike_scalp": {
                    "enabled": True,
                    "min_pnl_pct": 5,
                    "lookback_bars": 3,
                    "long_spike_pct": 8,
                    "close_pct": 25,
                },
            },
            "futures": {
                "stop_loss_pct": 4,
                "breakeven_after_peak": {
                    "enabled": True,
                    "arm_peak_pnl_pct": 1.5,
                    "buffer_pct": 0.2,
                },
                "take_profit_ladder": {
                    "enabled": True,
                    "levels": [
                        {"pnl_pct": 2, "close_pct": 40},
                        {"pnl_pct": 6, "close_pct": 30},
                    ],
                    "peak_arm_min_mark_pnl_pct": 0.5,
                },
                "core_exit_require_ma_and_pattern": True,
                "core_exit_min_pnl_pct": -1,
                "core_ma_period": 25,
                "core_ma_kind": "sma",
                "spike_scalp": {
                    "enabled": True,
                    "min_pnl_pct": 2,
                    "lookback_bars": 3,
                    "long_spike_pct": 4,
                    "short_dump_pct": 4,
                    "rsi_oversold": 30,
                    "allow_without_rsi": True,
                    "close_pct": 40,
                },
                "stale_entry_exit": {
                    "enabled": True,
                    "max_minutes": 45,
                    "min_peak_pnl_pct": 0.4,
                    "close_pct": 100,
                },
                "chase_entry": {
                    "enabled": True,
                    "rsi_reduce": 80,
                    "size_mult_hot": 0.5,
                    "rsi_skip": 85,
                    "change_1h_reduce": 12,
                    "change_1h_skip": 22,
                },
            },
            "sector_rotation": {
                "enabled": True,
                "top_n_sectors": 2,
                "min_avg_change_pct": 3,
                "score_bonus": 8,
                "size_mult": 1.15,
            },
            "hedge": {
                "enabled": False,
                "min_spot_score": 58,
                "max_spot_score": 72,
                "futures_margin_usdt": 50,
                "hedge_side": "SHORT",
            },
        }
    },
}


def test_ladder() -> None:
    style = CFG["trading"]["profit_management"]["spot"]
    act = evaluate_ladder_take_profit(pnl_pct=13, style_cfg=style, taken=set())
    assert act is not None and act.level_key == "ladder:0" and act.close_pct == 30
    act2 = evaluate_ladder_take_profit(pnl_pct=26, style_cfg=style, taken={"ladder:0"})
    assert act2 is not None and act2.level_key == "ladder:1"
    assert evaluate_ladder_take_profit(pnl_pct=10, style_cfg=style) is None


def test_long_spike() -> None:
    # 近 3 根上涨 >8%
    candles = [_c(10, 10.2, 9.9, 10, t=i) for i in range(5)]
    candles += [
        _c(10, 10.5, 9.9, 10.2, t=5),
        _c(10.2, 10.8, 10.1, 10.6, t=6),
        _c(10.6, 11.5, 10.5, 11.2, t=7),  # from 10.2 → 11.2 ≈ +9.8%
    ]
    act = evaluate_spike_scalp(candles, side="spot", pnl_pct=6, config=CFG)
    assert act is not None and act.alert_type == "SPIKE_SCALP" and act.close_pct == 25


def test_short_dump() -> None:
    candles = [_c(20, 20.2, 19.8, 20, t=i) for i in range(5)]
    candles += [
        _c(20, 20.1, 19.5, 19.8, t=5),
        _c(19.8, 19.9, 18.5, 18.8, t=6),
        _c(18.8, 18.9, 17.5, 17.8, t=7),  # from 19.8 → 17.8 ≈ -10%
    ]
    act = evaluate_spike_scalp(candles, side="SHORT", pnl_pct=5, config=CFG)
    assert act is not None and "暴跌" in act.reason


def test_actions_priority() -> None:
    candles = [_c(10, 10.2, 9.9, 10, t=i) for i in range(5)]
    candles += [
        _c(10, 10.5, 9.9, 10.2, t=5),
        _c(10.2, 10.8, 10.1, 10.6, t=6),
        _c(10.6, 11.5, 10.5, 11.2, t=7),
    ]
    acts = evaluate_profit_actions(candles, side="spot", pnl_pct=13, config=CFG)
    assert acts and acts[0].alert_type == "SPIKE_SCALP"
    assert any(a.alert_type == "PARTIAL_TAKE_PROFIT" for a in acts)


def test_sector_bias() -> None:
    assert sector_of_symbol("PEPEUSDT") == "meme"
    assert sector_of_symbol("FETUSDT") == "ai"
    assert sector_of_symbol("AAPLUSDT") == "stock"
    bias = compute_sector_bias(
        [
            {"symbol": "PEPEUSDT", "change_24h_pct": 12},
            {"symbol": "DOGEUSDT", "change_24h_pct": 8},
            {"symbol": "FETUSDT", "change_24h_pct": 1},
            {"symbol": "BTCUSDT", "change_24h_pct": 0.5},
            {"symbol": "AAPLUSDT", "change_24h_pct": 20},
        ],
        CFG,
    )
    assert "meme" in bias.hot_sectors
    assert "stock" not in bias.hot_sectors
    assert sector_score_bonus("PEPEUSDT", bias) == 8
    assert sector_score_bonus("BTCUSDT", bias) == 0
    assert sector_score_bonus("AAPLUSDT", bias) == 0


def test_hedge_default_off() -> None:
    assert hedge_intent_for_spot_buy(symbol="ETHUSDT", spot_score=65, config=CFG) is None
    on = {
        **CFG,
        "trading": {
            **CFG["trading"],
            "profit_management": {
                **CFG["trading"]["profit_management"],
                "hedge": {**CFG["trading"]["profit_management"]["hedge"], "enabled": True},
            },
        },
    }
    intent = hedge_intent_for_spot_buy(symbol="ETHUSDT", spot_score=65, config=on)
    assert intent and intent["side"] == "SHORT" and intent["margin_usdt"] == 50
    assert hedge_intent_for_spot_buy(symbol="ETHUSDT", spot_score=90, config=on) is None


def test_core_exit_requires_both() -> None:
    # 上行均线 + 无形态 → 不因单边清仓
    up = []
    for i in range(50):
        px = 10 + i * 0.05
        up.append(_c(px, px + 0.1, px - 0.05, px + 0.04, t=i))
    assert evaluate_core_trend_exit(up, side="spot", pnl_pct=5, config=CFG) is None


def test_ladder_peak_arm() -> None:
    style = CFG["trading"]["profit_management"]["futures"]
    # 现价 1% < 2% 档，但峰值曾 3% → 补锁
    act = evaluate_ladder_take_profit(
        pnl_pct=1.0, style_cfg=style, taken=set(), peak_pnl_pct=3.0
    )
    assert act is not None and act.level_key == "ladder:0"
    assert "峰值补锁" in act.reason
    # 现价跌破补锁地板 → 不触发
    assert (
        evaluate_ladder_take_profit(
            pnl_pct=0.2, style_cfg=style, taken=set(), peak_pnl_pct=3.0
        )
        is None
    )


def test_breakeven_after_peak() -> None:
    style = CFG["trading"]["profit_management"]["futures"]
    act = evaluate_breakeven_after_peak(
        side="LONG", pnl_pct=0.1, peak_pnl_pct=2.0, style_cfg=style, taken=set()
    )
    assert act is not None and act.alert_type == "BREAKEVEN_STOP"
    # 已分批不走峰值保本
    assert (
        evaluate_breakeven_after_peak(
            side="LONG",
            pnl_pct=0.1,
            peak_pnl_pct=2.0,
            style_cfg=style,
            taken={"ladder:0"},
        )
        is None
    )
    # 峰值不够
    assert (
        evaluate_breakeven_after_peak(
            side="LONG", pnl_pct=0.0, peak_pnl_pct=1.0, style_cfg=style, taken=set()
        )
        is None
    )


def test_stale_entry_exit() -> None:
    style = CFG["trading"]["profit_management"]["futures"]
    act = evaluate_stale_entry_exit(hold_minutes=50, peak_pnl_pct=0.1, style_cfg=style)
    assert act is not None and act.alert_type == "STALE_ENTRY_EXIT"
    assert evaluate_stale_entry_exit(hold_minutes=20, peak_pnl_pct=0.0, style_cfg=style) is None
    assert evaluate_stale_entry_exit(hold_minutes=50, peak_pnl_pct=1.0, style_cfg=style) is None


def test_chase_entry_adjustment() -> None:
    mult, note = chase_entry_adjustment(
        side="LONG", rsi=88, change_1h_pct=5, config=CFG
    )
    assert mult == 0.0 and note and "跳过" in note
    mult2, note2 = chase_entry_adjustment(
        side="LONG", rsi=82, change_1h_pct=5, config=CFG
    )
    assert mult2 == 0.5 and note2 and "降仓" in note2
    mult3, note3 = chase_entry_adjustment(
        side="LONG", rsi=60, change_1h_pct=15, config=CFG
    )
    assert mult3 == 0.5 and note3
    mult4, note4 = chase_entry_adjustment(
        side="LONG", rsi=60, change_1h_pct=5, config=CFG
    )
    assert mult4 == 1.0 and note4 is None
    # 空头不做追高过滤
    assert chase_entry_adjustment(side="SHORT", rsi=90, change_1h_pct=30, config=CFG) == (
        1.0,
        None,
    )


def test_futures_actions_include_peak_be() -> None:
    candles = [_c(10, 10.2, 9.9, 10, t=i) for i in range(8)]
    acts = evaluate_profit_actions(
        candles,
        side="LONG",
        pnl_pct=0.1,
        config=CFG,
        peak_pnl_pct=2.0,
        hold_minutes=10,
    )
    assert acts and acts[0].alert_type == "BREAKEVEN_STOP"


def main() -> None:
    test_ladder()
    test_long_spike()
    test_short_dump()
    test_actions_priority()
    test_sector_bias()
    test_hedge_default_off()
    test_core_exit_requires_both()
    test_ladder_peak_arm()
    test_breakeven_after_peak()
    test_stale_entry_exit()
    test_chase_entry_adjustment()
    test_futures_actions_include_peak_be()
    print("test_profit_management: OK")


if __name__ == "__main__":
    main()
