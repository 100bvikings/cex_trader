#!/usr/bin/env python3
"""告警方向推断 + API 序列化字段。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.serializers import alert_signal_to_dict, row_to_alert  # noqa: E402
from core.alert_direction import direction_label_zh, infer_alert_direction  # noqa: E402
from core.models import AlertLevel, AlertSignal, Market, PumpMetrics, ScoreBreakdown  # noqa: E402
from notifier.telegram import format_alert_message  # noqa: E402


def test_infer_matrix() -> None:
    assert infer_alert_direction("PUMP_USDT_M") == "LONG"
    assert infer_alert_direction("RESONANCE") == "LONG"
    assert infer_alert_direction("UPBIT_LISTING") == "LONG"
    assert infer_alert_direction("SHORT_SCORE_FOLLOW") == "SHORT"
    assert infer_alert_direction("SHORT_EXHAUSTION") == "SHORT"
    assert infer_alert_direction("FUT_TECH_SHORT") == "SHORT"
    assert infer_alert_direction("SELL_STOP_LOSS") == "EXIT"
    assert infer_alert_direction("FUT_TRAILING_STOP") == "EXIT"
    assert infer_alert_direction("UNKNOWN_XYZ") is None
    assert direction_label_zh("LONG") == "多"
    assert direction_label_zh("SHORT") == "空"
    assert direction_label_zh("EXIT") == "平"


def test_row_and_signal_serialize() -> None:
    row = {
        "id": 1,
        "symbol": "BTCUSDT",
        "market": "usdt_m",
        "alert_type": "PUMP_USDT_M",
        "alert_level": "A",
        "score": 90,
        "score_breakdown": "{}",
        "price": 1.0,
        "signal_time": "2026-12-14T00:00:00+00:00",
        "message": "",
        "trade_order_no": None,
        "alert_no": "A1",
        "exchange": "binance",
        "venues_seen": "[]",
        "signal_source": "binance_market",
    }
    out = row_to_alert(row)
    assert out["direction"] == "LONG" and out["direction_label"] == "多"

    signal = AlertSignal(
        symbol="ETHUSDT",
        market=Market.USDT_M,
        alert_type="SHORT_SCORE_FOLLOW",
        level=AlertLevel.A,
        score=ScoreBreakdown(total=88),
        price=2.0,
        metrics=PumpMetrics(),
        signal_time=datetime.now(timezone.utc),
    )
    d = alert_signal_to_dict(signal)
    assert d["direction"] == "SHORT" and d["direction_label"] == "空"


def test_telegram_includes_direction() -> None:
    signal = AlertSignal(
        symbol="VANAUSDT",
        market=Market.USDT_M,
        alert_type="PUMP_USDT_M",
        level=AlertLevel.A,
        score=ScoreBreakdown(total=81, momentum=50),
        price=1.23,
        metrics=PumpMetrics(),
        signal_time=datetime.now(timezone.utc),
    )
    text = format_alert_message(signal)
    assert "[多]" in text and "方向 多" in text


def main() -> None:
    test_infer_matrix()
    test_row_and_signal_serialize()
    test_telegram_includes_direction()
    print("test_alert_direction: OK")


if __name__ == "__main__":
    main()
