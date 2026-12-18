#!/usr/bin/env python3
"""中段开仓过滤 + ROE 止损换算。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import Candle
from core.profit_management import effective_stop_loss_pct, philosophy_text
from core.trend_context import mid_trend_entry_ok


def _c(i: int, close: float, high: float | None = None, low: float | None = None) -> Candle:
    h = high if high is not None else close * 1.002
    l = low if low is not None else close * 0.998
    t0 = 1_700_000_000_000 + i * 3_600_000
    return Candle(
        open_time=t0,
        open=close,
        high=h,
        low=l,
        close=close,
        volume=1000.0,
        close_time=t0 + 3_599_999,
        quote_volume=1000.0,
        trades=10,
        taker_buy_volume=500.0,
        taker_buy_quote_volume=500.0,
    )


def test_roe_stop_converts() -> None:
    cfg = {
        "trading": {
            "futures_paper": {"default_leverage": 5},
            "profit_management": {
                "futures": {"stop_loss_pct": 5, "stop_loss_basis": "roe"}
            },
        }
    }
    # 5% ROE / 5x = 1% 价格
    assert abs(effective_stop_loss_pct(cfg, "futures", 8, leverage=5) - 1.0) < 1e-9
    cfg["trading"]["profit_management"]["futures"]["stop_loss_basis"] = "price"
    assert abs(effective_stop_loss_pct(cfg, "futures", 8, leverage=5) - 5.0) < 1e-9


def test_philosophy() -> None:
    text = philosophy_text(
        {"trading": {"profit_management": {"philosophy": "只吃趋势中间段"}}}
    )
    assert "中间" in text


def test_mid_trend_rejects_extension() -> None:
    cfg = {
        "trading": {
            "mtf": {
                "enabled": True,
                "htf_trend_mode": "slope",
                "trend_ma_period": 5,
                "trend_ma_kind": "sma",
            },
            "profit_management": {
                "mid_trend": {
                    "enabled": True,
                    "min_htf_bars_in_trend": 2,
                    "max_extension_from_ma_pct": 2.0,
                    "swing_lookback": 10,
                    "min_swing_progress_pct": 10,
                    "max_swing_progress_pct": 90,
                }
            },
        }
    }
    # 平稳上行：价贴着缓升序列 → 延伸不大，应通过或因波段过滤
    base = [100 + i * 0.1 for i in range(40)]
    candles = [_c(i, base[i]) for i in range(40)]
    # 把最后一根拉飞：相对 MA 延伸过大
    candles[-1] = _c(39, 120.0, high=121.0, low=119.0)
    ok, why = mid_trend_entry_ok(
        side="LONG", entry_candles=candles, trend_candles=candles, config=cfg
    )
    assert not ok, why
    assert "结尾" in why or "延伸" in why


if __name__ == "__main__":
    test_roe_stop_converts()
    test_philosophy()
    test_mid_trend_rejects_extension()
    print("ok")
