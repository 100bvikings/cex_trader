"""15m/1h 追高口径 + 高分回撤开多。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.alert_entry_context import (  # noqa: E402
    bars_for_minutes,
    check_long_pullback,
    note_long_pullback,
    short_tf_chase_metrics,
)
from core.models import Candle, Market  # noqa: E402
from core.profit_management import chase_entry_adjustment  # noqa: E402
from core.pump_detector import bars_for_minutes as pump_bars  # noqa: E402
from core.pump_detector import compute_pump_metrics  # noqa: E402


def _c(o: float, h: float, l: float, c: float, i: int = 0) -> Candle:
    return Candle(
        open_time=i * 60_000,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=100.0,
        close_time=i * 60_000 + 59_999,
        quote_volume=1000.0,
        trades=10,
        taker_buy_volume=50.0,
        taker_buy_quote_volume=500.0,
    )


CFG = {
    "trading": {
        "profit_management": {
            "futures": {
                "chase_entry": {
                    "enabled": True,
                    "rsi_reduce": 68,
                    "size_mult_hot": 0.3,
                    "rsi_skip": 72,
                    "change_1h_reduce": 5,
                    "change_1h_skip": 10,
                }
            }
        },
        "futures_paper": {
            "open_triggers": {
                "long": {
                    "entry": {
                        "pullback": {
                            "enabled": True,
                            "min_pullback_pct": 2.0,
                            "max_wait_minutes": 90,
                            "cool_rsi_below": 72,
                        }
                    }
                }
            }
        },
    }
}


def test_bars_for_minutes_scaling() -> None:
    assert bars_for_minutes(60, 15) == 4
    assert bars_for_minutes(60, 60) == 1
    assert bars_for_minutes(60, 240) == 1
    assert pump_bars(15, 5) == 3
    assert pump_bars(60, 5) == 12


def test_pump_metrics_on_15m_uses_real_1h_window() -> None:
    # 4 根 15m：开 10 → 收 11 = +10%
    candles = [
        _c(10, 10.2, 9.9, 10.1, 0),
        _c(10.1, 10.3, 10.0, 10.2, 1),
        _c(10.2, 10.5, 10.1, 10.4, 2),
        _c(10.4, 11.2, 10.3, 11.0, 3),
    ]
    m = compute_pump_metrics(candles, Market.USDT_M, {}, interval_minutes=15)
    assert abs(m.change_1h_pct - 10.0) < 0.05  # 10 → 11


def test_pump_metrics_on_4h_no_longer_uses_12_bars_as_1h() -> None:
    candles = [_c(10 + i * 0.1, 10.2 + i * 0.1, 9.9, 10.1 + i * 0.1, i) for i in range(20)]
    m = compute_pump_metrics(candles, Market.USDT_M, {}, interval_minutes=240)
    # 4h 上「1h」退化为最近 1 根
    assert abs(m.change_1h_pct - ((candles[-1].close / candles[-1].open) - 1) * 100) < 1e-6


def test_bot_like_chase_skip_on_true_1h() -> None:
    # 对齐 BOT 94.6：1h +11.6% 应跳过；若误把 48h 当 1h 会失真
    size_mult, note = chase_entry_adjustment(
        side="LONG", rsi=71.5, change_1h_pct=11.6, config=CFG
    )
    assert size_mult <= 0
    assert note and "1h" in note


def test_short_tf_chase_metrics_from_15m() -> None:
    candles = []
    px = 10.0
    for i in range(40):
        nxt = px * (1.02 if i >= 36 else 1.001)
        candles.append(_c(px, max(px, nxt) * 1.01, min(px, nxt) * 0.99, nxt, i))
        px = nxt
    meta = short_tf_chase_metrics(
        candles_rsi=candles,
        candles_change=candles,
        rsi_interval_minutes=15,
        change_interval_minutes=15,
    )
    assert meta["rsi"] is not None
    assert meta["change_1h_pct"] is not None
    assert float(meta["change_1h_pct"]) > 5


def test_pullback_opens_after_chase_skip() -> None:
    store: dict = {}
    t0 = datetime(2026, 12, 17, 3, 57, tzinfo=timezone.utc)
    note_long_pullback(
        store,
        symbol="BOTUSDT",
        price=19.59,
        score=94.6,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        alert_level="A",
        reason="追高跳过 1h延伸+11.6%≥10%",
        config=CFG,
        rsi=71.5,
        change_1h_pct=11.6,
    )
    assert "BOTUSDT" in store
    # 回撤不足
    assert (
        check_long_pullback(
            store,
            symbol="BOTUSDT",
            price=19.2,
            now=t0 + timedelta(minutes=10),
            config=CFG,
            rsi=70.0,
            change_1h_pct=8.0,
        )
        is None
    )
    # 回撤达标但 RSI 仍热（须 ≥ cool_rsi_below）
    assert (
        check_long_pullback(
            store,
            symbol="BOTUSDT",
            price=18.9,
            now=t0 + timedelta(minutes=20),
            config=CFG,
            rsi=73.0,
            change_1h_pct=6.0,
        )
        is None
    )
    intent = check_long_pullback(
        store,
        symbol="BOTUSDT",
        price=18.9,
        now=t0 + timedelta(minutes=25),
        config=CFG,
        rsi=65.0,
        change_1h_pct=4.0,
    )
    assert intent is not None
    assert intent["pullback_pct"] >= 2.0
    assert intent["score"] == 94.6
    assert "BOTUSDT" not in store


def test_pullback_expires() -> None:
    store: dict = {}
    t0 = datetime(2026, 12, 17, 3, 57, tzinfo=timezone.utc)
    note_long_pullback(
        store,
        symbol="BOTUSDT",
        price=19.59,
        score=94.6,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        alert_level="A",
        reason="chase",
        config=CFG,
    )
    assert (
        check_long_pullback(
            store,
            symbol="BOTUSDT",
            price=18.0,
            now=t0 + timedelta(minutes=120),
            config=CFG,
            rsi=55.0,
            change_1h_pct=2.0,
        )
        is None
    )
    assert "BOTUSDT" not in store


def main() -> None:
    test_bars_for_minutes_scaling()
    test_pump_metrics_on_15m_uses_real_1h_window()
    test_pump_metrics_on_4h_no_longer_uses_12_bars_as_1h()
    test_bot_like_chase_skip_on_true_1h()
    test_short_tf_chase_metrics_from_15m()
    test_pullback_opens_after_chase_skip()
    test_pullback_expires()
    print("test_alert_entry_context: OK")


if __name__ == "__main__":
    main()
