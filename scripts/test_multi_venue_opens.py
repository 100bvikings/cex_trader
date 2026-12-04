"""open_on_all + 多所合约流水（不建本地仓）。"""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from analysis.db import Database
from exchanges.types import ExchangeId, Instrument, MarketKind
from exchanges.venue_exec import (
    place_venue_futures_market_open,
    record_venue_futures_trade,
)


class _FutTrader:
    def place_futures_market_open(self, *, base, side, margin_usdt, leverage=5, price=0.0):
        return {
            "code": "00000",
            "data": {"orderId": "f1"},
            "fill": {
                "order_id": "f1",
                "status": "filled",
                "quantity": 0.01,
                "price": 100.0,
                "cost_usdt": float(margin_usdt),
            },
        }


def test_place_venue_futures() -> None:
    out = place_venue_futures_market_open(
        {ExchangeId.BITGET: _FutTrader()},
        venue="bitget",
        base="BTC",
        side="SHORT",
        margin_usdt=200,
        leverage=5,
        price=100,
    )
    assert out["fill"]["status"] == "filled"


def test_record_venue_futures_no_position() -> None:
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "t.db"))
        now = datetime.now(timezone.utc)
        with db.session() as conn:
            tid, order_no = record_venue_futures_trade(
                db,
                conn,
                venue="okx",
                symbol="ETHUSDT",
                side="LONG",
                price=3000,
                cost_usdt=200,
                quantity=0.1,
                signal_time=now,
                alert_type="FUT_TECH",
                alert_level="A",
                score=80,
                score_breakdown={"venue": "okx"},
                exchange_order_id="o1",
            )
            assert tid > 0
            assert "OPEN_LONG" in order_no.upper() or order_no.startswith("OPEN")
            assert list(db.get_open_positions(conn, run_id="live", exchange="okx")) == []
            rows = db.get_trades(conn, exchange="okx", market="usdt_m")
            assert len(rows) == 1
            assert rows[0]["mode"] == "venue"


def test_open_on_all_config() -> None:
    import yaml

    root = Path(__file__).resolve().parents[1]
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["exchanges"].get("open_on_all") is True
    assert cfg["trading"]["mtf"].get("block_bottom_short") is False


if __name__ == "__main__":
    test_place_venue_futures()
    test_record_venue_futures_no_position()
    test_open_on_all_config()
    print("ok")
