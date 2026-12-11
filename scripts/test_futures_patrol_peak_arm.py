#!/usr/bin/env python3
"""合约巡逻：K 线抬峰值 + 峰值补锁分批 / 峰值保本 / 未红时间止损。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.futures_patrol import evaluate_futures_positions
from core.models import Candle


def _c(o: float, h: float, l: float, c: float, *, t_ms: int, vol: float = 100.0) -> Candle:
    return Candle(
        open_time=t_ms,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=vol,
        close_time=t_ms + 60_000,
        quote_volume=vol * c,
        trades=10,
        taker_buy_volume=vol * 0.5,
        taker_buy_quote_volume=vol * c * 0.5,
    )


class _FakeRest:
    def __init__(self, mark: float, candles: list[Candle]) -> None:
        self.mark = mark
        self.candles = candles

    def get_futures_prices(self, symbols: list[str]) -> dict[str, float]:
        return {s: self.mark for s in symbols}

    def get_klines(
        self, symbol: str, interval: str, market: str = "usdt_m", limit: int = 80
    ) -> list[list[Any]]:
        # Candle.from_kline 期望 Binance kline 数组
        out = []
        for c in self.candles[-limit:]:
            out.append(
                [
                    c.open_time,
                    str(c.open),
                    str(c.high),
                    str(c.low),
                    str(c.close),
                    str(c.volume),
                    c.close_time,
                    str(c.quote_volume),
                    c.trades,
                    str(c.taker_buy_volume),
                    str(c.taker_buy_quote_volume),
                    "0",
                ]
            )
        return out


CFG = {
    "trading": {
        "profit_management": {
            "futures": {
                "stop_loss_pct": 3,
                "max_hold_hours": 24,
                "patrol_interval": "15m",
                "patrol_kline_limit": 80,
                "breakeven_after_partial": {"enabled": True, "buffer_pct": 0.2},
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
                "spike_scalp": {"enabled": False},
                "core_exit_require_ma_and_pattern": False,
                "stale_entry_exit": {
                    "enabled": True,
                    "max_minutes": 45,
                    "min_peak_pnl_pct": 0.4,
                    "close_pct": 100,
                },
            }
        }
    }
}

RISK = {
    "hard_rules_override": True,
    "stop_loss_pct": 3,
    "trailing_stop_pct": 9000,
    "max_hold_hours": 24,
    "ma_invalidation": {"enabled": False},
}


def test_peak_arm_partial_from_candle_high() -> None:
    """K 线曾冲到 +3%，现价仅 +1% → 仍应峰值补锁第一档。"""
    now = datetime.now(timezone.utc)
    entry_t = now - timedelta(hours=1)
    entry_ms = int(entry_t.timestamp() * 1000)
    candles = [
        _c(100, 100.5, 99.8, 100.2, t_ms=entry_ms),
        _c(100.2, 103.5, 100.0, 102.0, t_ms=entry_ms + 900_000),  # high +3.5%
        _c(102.0, 102.2, 100.8, 101.0, t_ms=entry_ms + 1_800_000),  # close +1%
    ]
    rest = _FakeRest(mark=101.0, candles=candles)
    pos = {
        "id": 1,
        "symbol": "TESTUSDT",
        "position_side": "LONG",
        "entry_price": 100.0,
        "peak_price": 100.0,  # 仅靠 mark 从未记到 103.5
        "trough_price": 100.0,
        "entry_time": entry_t.isoformat(),
        "_partial_taken": [],
    }
    hits = evaluate_futures_positions(
        positions=[pos],
        rest=rest,  # type: ignore[arg-type]
        risk=RISK,
        db=None,
        signal_time=now,
        config=CFG,
    )
    assert hits, "expected peak-arm partial"
    hit = hits[0]
    assert hit.sell.alert_type == "FUT_PARTIAL_TAKE_PROFIT"
    assert hit.sell.level_key == "ladder:0"
    assert float(pos["peak_price"]) >= 103.0


def test_breakeven_after_peak() -> None:
    now = datetime.now(timezone.utc)
    entry_t = now - timedelta(minutes=30)
    entry_ms = int(entry_t.timestamp() * 1000)
    candles = [
        _c(100, 102.5, 99.9, 102.0, t_ms=entry_ms),
        _c(102.0, 102.2, 100.0, 100.05, t_ms=entry_ms + 900_000),
    ]
    rest = _FakeRest(mark=100.05, candles=candles)
    pos = {
        "id": 2,
        "symbol": "BEUSDT",
        "position_side": "LONG",
        "entry_price": 100.0,
        "peak_price": 102.5,
        "trough_price": 100.0,
        "entry_time": entry_t.isoformat(),
        "_partial_taken": [],
    }
    hits = evaluate_futures_positions(
        positions=[pos],
        rest=rest,  # type: ignore[arg-type]
        risk=RISK,
        db=None,
        signal_time=now,
        config=CFG,
    )
    assert hits and hits[0].sell.alert_type == "FUT_BREAKEVEN_STOP"


def test_trailing_after_partial_tighter() -> None:
    """已分批后用 trailing_after_partial_pct=5，比默认 12 更早触发。"""
    now = datetime.now(timezone.utc)
    entry_t = now - timedelta(hours=2)
    entry_ms = int(entry_t.timestamp() * 1000)
    # 峰值 110，现价 104 → 自峰值回撤 ≈5.45%
    candles = [
        _c(100, 110, 99.5, 108, t_ms=entry_ms),
        _c(108, 109, 103.5, 104, t_ms=entry_ms + 900_000),
    ]
    cfg = {
        "trading": {
            "profit_management": {
                "futures": {
                    **CFG["trading"]["profit_management"]["futures"],
                    "trailing_after_partial_pct": 5,
                    "spike_scalp": {"enabled": False},
                    "take_profit_ladder": {"enabled": False},
                    "breakeven_after_peak": {"enabled": False},
                    "stale_entry_exit": {"enabled": False},
                    "core_exit_require_ma_and_pattern": False,
                }
            }
        }
    }
    risk = {
        **RISK,
        "trailing_stop_pct": 12,
        "min_peak_arm_pct": 3,
    }
    rest = _FakeRest(mark=104.0, candles=candles)
    pos = {
        "id": 9,
        "symbol": "TRAILUSDT",
        "position_side": "LONG",
        "entry_price": 100.0,
        "peak_price": 110.0,
        "trough_price": 100.0,
        "entry_time": entry_t.isoformat(),
        "_partial_taken": ["ladder:0"],
    }
    hits = evaluate_futures_positions(
        positions=[pos],
        rest=rest,  # type: ignore[arg-type]
        risk=risk,
        db=None,
        signal_time=now,
        config=cfg,
    )
    assert hits and hits[0].sell.alert_type == "FUT_TRAILING_STOP"
    assert float(hits[0].sell.score.details.get("trail_pct_used") or 0) == 5.0


def test_stale_entry_exit() -> None:
    now = datetime.now(timezone.utc)
    entry_t = now - timedelta(minutes=50)
    entry_ms = int(entry_t.timestamp() * 1000)
    candles = [
        _c(100, 100.2, 99.5, 99.8, t_ms=entry_ms),
        _c(99.8, 100.1, 99.0, 99.2, t_ms=entry_ms + 900_000),
    ]
    rest = _FakeRest(mark=99.2, candles=candles)
    pos = {
        "id": 3,
        "symbol": "STALEUSDT",
        "position_side": "LONG",
        "entry_price": 100.0,
        "peak_price": 100.2,
        "trough_price": 99.0,
        "entry_time": entry_t.isoformat(),
        "_partial_taken": [],
    }
    hits = evaluate_futures_positions(
        positions=[pos],
        rest=rest,  # type: ignore[arg-type]
        risk=RISK,
        db=None,
        signal_time=now,
        config=CFG,
    )
    assert hits and hits[0].sell.alert_type == "FUT_STALE_ENTRY_EXIT"


def main() -> None:
    test_peak_arm_partial_from_candle_high()
    test_breakeven_after_peak()
    test_trailing_after_partial_tighter()
    test_stale_entry_exit()
    print("test_futures_patrol_peak_arm: OK")


if __name__ == "__main__":
    main()
