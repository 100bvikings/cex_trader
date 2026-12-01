#!/usr/bin/env python3
"""入场质量评分：旧 ~60 → 高分，旧 ~100 → ~60。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import Candle, Market, PumpMetrics
from core.scoring.engine import ScoringEngine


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
        trades=20,
        taker_buy_volume=vol * 0.55,
        taker_buy_quote_volume=vol * c * 0.55,
    )


def _engine() -> ScoringEngine:
    cfg = {
        "indicators": {"rsi_period": 14, "macd": [12, 26, 9], "ema": [20, 50]},
        "scoring": {
            "alert_min_score": 55,
            "strong_alert_min_score": 72,
            "momentum_min_for_a": 35,
            "entry_quality": {
                "enabled": True,
                "remap_anchors": [
                    [0, 0],
                    [40, 48],
                    [50, 68],
                    [60, 96],
                    [70, 88],
                    [80, 72],
                    [90, 62],
                    [100, 58],
                ],
                "rsi_ideal_low": 45,
                "rsi_ideal_high": 65,
                "rsi_ideal_bonus": 6,
                "rsi_hot_start": 72,
                "rsi_hot_full": 88,
                "rsi_hot_penalty": -8,
                "change_1h_soft": 8,
                "change_1h_hard": 22,
                "change_1h_penalty": -6,
                "change_24h_soft": 18,
                "change_24h_hard": 45,
                "change_24h_penalty": -5,
                "momentum_soft": 72,
                "momentum_hard": 95,
                "momentum_chase_penalty": -5,
                "tweak_floor": -12,
                "tweak_ceiling": 8,
            },
            "bonuses": {"multi_window": 10, "momentum_volume_sync": 8},
            "weights": {
                "spot": {
                    "momentum": 0.25,
                    "volume_price": 0.25,
                    "technical": 0.20,
                    "chip_leverage": 0.10,
                    "catalyst": 0.15,
                    "flow": 0.05,
                }
            },
            "dimensions": {
                "momentum": {
                    "max_scores": {
                        "rolling_1m": 40,
                        "rolling_5m": 30,
                        "kline_15m": 20,
                        "acceleration": 10,
                    },
                    "acceleration_ratio": 2.0,
                    "momentum_peak_ratio": 1.6,
                    "momentum_fade_span": 2.2,
                    "momentum_fade_floor": 0.45,
                },
                "volume_price": {
                    "volume_ratio_tiers": [1.5, 2.0, 3.0, 5.0],
                    "volume_ratio_scores": [10, 18, 28, 35],
                    "taker_buy_ratio_bullish": 0.52,
                    "taker_buy_ratio_bearish": 0.45,
                    "obv_lookback": 6,
                },
                "technical": {
                    "penalty_rsi_above": 85,
                    "penalty_rsi_above_points": -20,
                    "rsi_ideal_low": 45,
                    "rsi_ideal_high": 65,
                    "rsi_ideal_bonus": 12,
                    "rsi_hot_score_cut": 12,
                    "patterns": {"enabled": False},
                },
                "chip_leverage": {"spot": {}},
                "catalyst": {"s_grade_triggers": [], "new_listing_bonus": 35},
                "flow": {},
            },
        },
    }
    eng = ScoringEngine(cfg)
    eng.set_pump_config(
        {
            "spot": {
                "rolling_1m": {"min_price_change_pct": 3},
                "rolling_5m": {"min_price_change_pct": 8},
                "kline_15m": {"min_price_change_pct": 15},
            }
        }
    )
    return eng


def _metrics(**kwargs: object) -> PumpMetrics:
    return PumpMetrics(**kwargs)  # type: ignore[arg-type]


def test_remap_anchors() -> None:
    eng = _engine()
    eq = eng.cfg["entry_quality"]
    assert abs(eng._remap_pump_to_entry(60, eq) - 96) < 0.1
    assert abs(eng._remap_pump_to_entry(100, eq) - 58) < 0.1
    assert 60 <= eng._remap_pump_to_entry(90, eq) <= 65


def test_apply_entry_quality_remap() -> None:
    eng = _engine()

    sweet_m = _metrics(change_1h_pct=5.5, change_24h_pct=9.0)
    sweet_total, sweet_d, sweet_notes = eng._apply_entry_quality(
        62.0, momentum=55.0, rsi=58.0, metrics=sweet_m
    )
    assert sweet_total >= 90, (sweet_total, sweet_d, sweet_notes)
    assert sweet_d > 0

    chase_m = _metrics(change_1h_pct=25.0, change_24h_pct=48.0)
    chase_total, chase_d, chase_notes = eng._apply_entry_quality(
        95.0, momentum=90.0, rsi=82.0, metrics=chase_m
    )
    assert 45 <= chase_total <= 65, (chase_total, chase_d, chase_notes)
    assert chase_d < 0
    assert sweet_total > chase_total + 20, (sweet_total, chase_total)


def test_momentum_fades_extreme() -> None:
    eng = _engine()
    candles: list[Candle] = []
    px = 100.0
    for i in range(60):
        nxt = px + (0.2 if i % 3 else -0.05)
        candles.append(_c(px, max(px, nxt) + 0.02, min(px, nxt) - 0.02, nxt, t=i, vol=120))
        px = nxt

    mild = eng._score_momentum(
        candles,
        _metrics(change_1m_pct=3.2, change_5m_pct=8.5, change_15m_pct=16.0),
        Market.SPOT,
        eng.cfg["dimensions"]["momentum"],
    )
    extreme = eng._score_momentum(
        candles,
        _metrics(change_1m_pct=18.0, change_5m_pct=40.0, change_15m_pct=70.0),
        Market.SPOT,
        eng.cfg["dimensions"]["momentum"],
    )
    assert mild > 40, mild
    assert extreme < 95, extreme
    assert extreme < mild * 1.35, (mild, extreme)


def test_disabled_passthrough() -> None:
    eng = _engine()
    eng.cfg["entry_quality"]["enabled"] = False
    m = _metrics(change_1h_pct=30, change_24h_pct=50)
    total, delta, notes = eng._apply_entry_quality(90.0, momentum=88.0, rsi=85.0, metrics=m)
    assert total == 90.0 and delta == 0.0 and notes == []


def main() -> None:
    test_remap_anchors()
    test_apply_entry_quality_remap()
    test_momentum_fades_extreme()
    test_disabled_passthrough()
    print("test_entry_quality_score: OK")


if __name__ == "__main__":
    main()
