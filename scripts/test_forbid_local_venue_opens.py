"""非币安开仓：只所内实下，禁止本地 positions。"""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from analysis.db import Database
from exchanges.types import ExchangeId, MarketKind
from exchanges.venue_exec import (
    extract_order_id,
    place_venue_spot_market_buy,
    record_venue_fill_trade,
)


class _FakeTrader:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        self.calls.append({"market": market, "base": base, "quote_usdt": quote_usdt})
        return {
            "code": "00000",
            "data": {"orderId": "bg-1"},
            "fill": {
                "order_id": "bg-1",
                "status": "filled",
                "quantity": 0.001,
                "price": 100_000,
                "cost_usdt": quote_usdt,
            },
        }


def test_place_venue_spot_market_buy() -> None:
    fake = _FakeTrader()
    traders = {ExchangeId.BITGET: fake}
    out = place_venue_spot_market_buy(
        traders, venue="bitget", base="BTC", quote_usdt=100
    )
    assert out["data"]["orderId"] == "bg-1"
    assert out["fill"]["status"] == "filled"
    assert fake.calls[0]["base"] == "BTC"
    assert fake.calls[0]["quote_usdt"] == 100


def test_record_venue_fill_has_no_position() -> None:
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "t.db"))
        now = datetime.now(timezone.utc)
        with db.session() as conn:
            tid, order_no = record_venue_fill_trade(
                db,
                conn,
                venue="bitget",
                symbol="BTCUSDT",
                price=100_000,
                cost_usdt=100,
                quantity=0.001,
                signal_time=now,
                alert_type="PUMP_SPOT",
                alert_level="A",
                score=80,
                score_breakdown={"venue": "bitget"},
                exchange_order_id="bg-1",
            )
            assert tid > 0
            assert order_no.startswith("BUY")
            opens = db.get_open_positions(conn, run_id="live", exchange="bitget")
            assert list(opens) == []
            row = conn.execute(
                "SELECT side, exchange, position_id, mode FROM trade_records WHERE id=?",
                (tid,),
            ).fetchone()
            assert row["side"] == "buy"
            assert row["exchange"] == "bitget"
            assert row["mode"] == "venue"
            assert row["position_id"] is None
            # 看板默认查询必须能看到 venue 成交（否则 Bitget 交易页空白）
            listed = db.get_trades(conn, exchange="bitget", limit=10)
            assert len(listed) == 1
            assert listed[0]["id"] == tid


def test_extract_order_id() -> None:
    assert extract_order_id({"data": {"orderId": "x"}}) == "x"
    assert extract_order_id({"data": [{"ordId": "y"}]}) == "y"


if __name__ == "__main__":
    test_place_venue_spot_market_buy()
    test_extract_order_id()
    test_record_venue_fill_has_no_position()
    print("ok")
