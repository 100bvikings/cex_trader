"""Bitget：仅确认成交后才记流水；SENT/live 不算买入。"""

from __future__ import annotations

from exchanges.bitget_adapter import parse_bitget_spot_fill
from exchanges.types import ExchangeId, MarketKind
from exchanges.venue_exec import (
    extract_venue_buy_fill,
    place_venue_spot_market_buy,
    record_venue_fill_trade,
)


def test_parse_sent_is_unfilled() -> None:
    fill = parse_bitget_spot_fill(
        {"orderId": "1", "status": "sent", "baseVolume": "0", "priceAvg": "0"}
    )
    assert fill["status"] == "sent"
    assert fill["quantity"] == 0.0


def test_parse_filled() -> None:
    fill = parse_bitget_spot_fill(
        {
            "orderId": "9",
            "status": "filled",
            "baseVolume": "0.01",
            "quoteVolume": "100",
            "priceAvg": "10000",
        }
    )
    assert fill["quantity"] == 0.01
    assert fill["cost_usdt"] == 100.0
    assert fill["price"] == 10000.0


def test_place_requires_fill_on_bitget_client() -> None:
    class _Client:
        def place_market_buy(self, *, market, base, quote_usdt):
            assert market == MarketKind.SPOT
            return {
                "code": "00000",
                "data": {"orderId": "bg-filled"},
                "fill": {
                    "order_id": "bg-filled",
                    "status": "filled",
                    "quantity": 0.002,
                    "price": 50000,
                    "cost_usdt": 100,
                },
            }

    out = place_venue_spot_market_buy(
        {ExchangeId.BITGET: _Client()}, venue="bitget", base="BTC", quote_usdt=100
    )
    fill = extract_venue_buy_fill(out, fallback_price=1, fallback_quote=100)
    assert fill["quantity"] == 0.002
    assert fill["order_id"] == "bg-filled"


def test_record_rejects_zero_qty() -> None:
    import tempfile
    from datetime import datetime, timezone
    from pathlib import Path

    from analysis.db import Database

    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "t.db"))
        with db.session() as conn:
            try:
                record_venue_fill_trade(
                    db,
                    conn,
                    venue="bitget",
                    symbol="BTCUSDT",
                    price=1,
                    cost_usdt=0,
                    quantity=0,
                    signal_time=datetime.now(timezone.utc),
                    alert_type="PUMP_SPOT",
                    alert_level="A",
                    score=1,
                    score_breakdown={},
                    exchange_order_id="x",
                )
                raise AssertionError("expected ValueError")
            except ValueError:
                pass


if __name__ == "__main__":
    test_parse_sent_is_unfilled()
    test_parse_filled()
    test_place_requires_fill_on_bitget_client()
    test_record_rejects_zero_qty()
    print("ok")
