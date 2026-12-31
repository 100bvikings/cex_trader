"""重复开仓防护：交易所已有仓不再下单；成交后记账遇锁要重试。"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from trading.live_futures import LiveFuturesExecutor


class _Client:
    def __init__(self, risk_rows) -> None:
        self.risk_rows = risk_rows
        self.orders = 0
        self.api_key = "k"
        self.api_secret = "s"
        self.base_url = "https://demo-fapi.binance.com"

    def request(self, method, path, params=None, *, signed=False):
        if path == "/fapi/v2/positionRisk":
            if isinstance(self.risk_rows, Exception):
                raise self.risk_rows
            return self.risk_rows
        if path == "/fapi/v1/order":
            self.orders += 1
            return {
                "orderId": 9000 + self.orders,
                "clientOrderId": f"c{self.orders}",
                "status": "FILLED",
                "avgPrice": "0.0278",
                "executedQty": "18066",
            }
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
    fut.mmr = 0.005
    fut.max_open = 5
    fut.min_notional_usdt = 100
    fut.max_notional_usdt = 500
    fut.fixed_margin_usdt = 100
    fut._positions = {}
    fut._opening = set()
    fut._client = client
    fut.ensure_futures_tradable = lambda *a, **k: True
    fut._ensure_hedge_mode = lambda: None
    fut.set_margin_type = lambda *a, **k: None
    fut.set_leverage = lambda *a, **k: None
    fut._market_qty = lambda symbol, qty, price=None: float(qty)
    fut.get_wallet_balance = lambda: 5000.0
    fut._futures_lot_filters = lambda symbol: {"min_notional": 5}
    fut._resolve_open_fill = lambda order, symbol, fallback_price: (0.0278, 18066.0, 0.1)

    def _place(**kwargs):
        client.orders += 1
        return {
            "orderId": 9000 + client.orders,
            "clientOrderId": f"c{client.orders}",
            "status": "FILLED",
            "avgPrice": "0.0278",
            "executedQty": "18066",
        }

    fut.place_market_order = _place
    return fut


def _held_row() -> dict:
    return {
        "symbol": "POPCATUSDT",
        "positionAmt": "18066",
        "positionSide": "LONG",
        "entryPrice": "0.0278",
        "markPrice": "0.0278",
        "leverage": "5",
        "isolatedMargin": "100",
    }


def test_existing_exchange_position_is_adopted_without_order() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        client = _Client([_held_row()])
        fut = _executor(db, client)
        with db.session() as conn:
            rec = fut.open_position(
                conn, symbol="POPCATUSDT", side="LONG", price=0.0278, margin_usdt=100
            )
            opens = db.get_open_positions(conn, "live", market="usdt_m")
        assert rec is None
        assert client.orders == 0
        assert len(opens) == 1
        assert float(opens[0]["quantity"]) == 18066


def test_unknown_exchange_position_blocks_open() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        client = _Client(RuntimeError("timeout"))
        fut = _executor(db, client)
        with db.session() as conn:
            rec = fut.open_position(
                conn, symbol="POPCATUSDT", side="LONG", price=0.0278, margin_usdt=100
            )
        assert rec is None
        assert client.orders == 0


def test_in_flight_open_blocks_second_order() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        client = _Client([])
        fut = _executor(db, client)
        fut._opening.add(("POPCATUSDT", "LONG"))
        with db.session() as conn:
            rec = fut.open_position(
                conn, symbol="POPCATUSDT", side="LONG", price=0.0278, margin_usdt=100
            )
        assert rec is None
        assert client.orders == 0


def test_book_retries_after_database_locked() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        client = _Client([])
        fut = _executor(db, client)
        calls = {"n": 0}
        real_insert = db.insert_position

        def _flaky(conn, row):
            calls["n"] += 1
            if calls["n"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return real_insert(conn, row)

        db.insert_position = _flaky
        with db.session() as conn:
            rec = fut.open_position(
                conn,
                symbol="POPCATUSDT",
                side="LONG",
                price=0.0278,
                margin_usdt=100,
                alert_type="UPBIT_LISTING",
            )
            opens = db.get_open_positions(conn, "live", market="usdt_m")
            trades = conn.execute(
                "SELECT side FROM trade_records WHERE symbol='POPCATUSDT'"
            ).fetchall()
            again = fut.open_position(
                conn, symbol="POPCATUSDT", side="LONG", price=0.0278, margin_usdt=100
            )
        assert rec is not None
        assert calls["n"] == 2
        assert client.orders == 1
        assert again is None
        assert len(opens) == 1
        assert [row["side"] for row in trades] == ["open_long"]


if __name__ == "__main__":
    test_existing_exchange_position_is_adopted_without_order()
    test_unknown_exchange_position_blocks_open()
    test_in_flight_open_blocks_second_order()
    test_book_retries_after_database_locked()
    print("ok")
