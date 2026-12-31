"""市价平仓数量超过 MARKET_LOT_SIZE.maxQty 时要拆单，否则交易所拒单、止损和一键平仓都平不掉。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from trading.live_futures import LiveFuturesExecutor

MAX_QTY = 1_000_000


class _Client:
    api_key = "k"
    api_secret = "s"
    base_url = "https://demo-fapi.binance.com"

    def __init__(self, *, fail_on_order: int | None = None) -> None:
        self.orders: list[float] = []
        self.fail_on_order = fail_on_order
        self.next_id = 1

    def request(self, method, path, params=None, *, signed=False):
        params = params or {}
        if path == "/fapi/v1/exchangeInfo":
            return {
                "symbols": [
                    {
                        "symbol": "TOWNSUSDT",
                        "status": "TRADING",
                        "quantityPrecision": 0,
                        "filters": [
                            {"filterType": "LOT_SIZE", "stepSize": "1", "minQty": "1"},
                            {
                                "filterType": "MARKET_LOT_SIZE",
                                "stepSize": "1",
                                "minQty": "1",
                                "maxQty": str(MAX_QTY),
                            },
                            {"filterType": "MIN_NOTIONAL", "notional": "5"},
                        ],
                    }
                ]
            }
        if path == "/fapi/v1/order" and method == "POST":
            qty = float(params["quantity"])
            if qty > MAX_QTY:
                raise RuntimeError('400 {"code":-4005,"msg":"Quantity greater than max quantity."}')
            if self.fail_on_order is not None and len(self.orders) + 1 == self.fail_on_order:
                raise RuntimeError("temporary failure")
            self.orders.append(qty)
            oid = self.next_id
            self.next_id += 1
            return {
                "orderId": oid,
                "status": "FILLED",
                "avgPrice": "0.00059",
                "executedQty": str(qty),
                "cumQuote": str(qty * 0.00059),
            }
        if path == "/fapi/v1/userTrades":
            return []
        if path == "/fapi/v2/balance":
            return [{"asset": "USDT", "availableBalance": "1000"}]
        if path == "/fapi/v2/positionRisk":
            return []
        raise AssertionError(f"unexpected {method} {path}")


def _executor(db: Database, client: _Client) -> LiveFuturesExecutor:
    fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
    fut.db = db
    fut.run_id = "live"
    fut.mode = "binance_demo"
    fut.market = "usdt_m"
    fut.enabled = True
    fut.default_leverage = 5
    fut.margin_type = "ISOLATED"
    fut._positions = {}
    fut._client = client
    fut._lot_filter_cache = {}
    fut._symbol_row_cache = {}
    return fut


def _open(db: Database, qty: float) -> int:
    with db.session() as conn:
        return db.insert_position(
            conn,
            {
                "symbol": "TOWNSUSDT",
                "market": "usdt_m",
                "entry_price": 0.00065,
                "entry_cost_usdt": 305.0,
                "quantity": qty,
                "peak_price": 0.00065,
                "status": "open",
                "entry_time": "2026-12-22T22:49:01+00:00",
                "run_id": "live",
                "position_side": "LONG",
                "leverage": 5,
                "margin_usdt": 305.0,
                "exchange": "binance",
            },
        )


def test_close_above_market_max_qty_is_split() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        pid = _open(db, 2_328_489)
        client = _Client()
        fut = _executor(db, client)
        with db.session() as conn:
            fut.restore_from_db(conn)
            rec = fut.close_position(conn, pid, price=0.00059, alert_type="FUT_STOP_LOSS")
        assert rec is not None
        assert client.orders == [1_000_000.0, 1_000_000.0, 328_489.0], client.orders
        assert rec.quantity == 2_328_489.0
        assert rec.pnl_usdt is not None and rec.pnl_usdt < 0
        with db.session() as conn:
            row = db.get_position_by_id(conn, pid)
        assert row["status"] == "closed"


def test_partial_split_fill_keeps_remainder_open() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        pid = _open(db, 2_328_489)
        client = _Client(fail_on_order=2)
        fut = _executor(db, client)
        with db.session() as conn:
            fut.restore_from_db(conn)
            rec = fut.close_position(conn, pid, price=0.00059, alert_type="CLOSE_ALL")
            row = db.get_position_by_id(conn, pid)
        assert rec is not None and rec.quantity == 1_000_000.0
        assert row["status"] == "open"
        assert float(row["quantity"]) == 1_328_489.0


def test_close_all_splits_and_reports_only_flat_positions() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        pid = _open(db, 2_328_489)
        client = _Client()
        fut = _executor(db, client)
        with db.session() as conn:
            fut.restore_from_db(conn)
            recs = fut.close_all(conn, {"TOWNSUSDT": 0.00059})
            row = db.get_position_by_id(conn, pid)
        assert len(recs) == 1
        assert client.orders == [1_000_000.0, 1_000_000.0, 328_489.0], client.orders
        assert row["status"] == "closed"


def test_close_within_limit_is_single_order() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        pid = _open(db, 500_000)
        client = _Client()
        fut = _executor(db, client)
        with db.session() as conn:
            fut.restore_from_db(conn)
            assert fut.close_position(conn, pid, price=0.00059) is not None
        assert client.orders == [500_000.0]


if __name__ == "__main__":
    test_close_above_market_max_qty_is_split()
    test_partial_split_fill_keeps_remainder_open()
    test_close_all_splits_and_reports_only_flat_positions()
    test_close_within_limit_is_single_order()
    print("ok")
