"""Venue isolation helpers: market id normalize + daily report exchange filter."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from analysis.daily_report import fetch_sell_trades_for_day
from api.venue_market import _venue_id


def test_venue_id_normalize() -> None:
    assert _venue_id(None) == "binance"
    assert _venue_id("") == "binance"
    assert _venue_id("all") == "binance"
    assert _venue_id("OKX") == "okx"
    assert _venue_id("bitget") == "bitget"


def _seed_trades(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE trade_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mode TEXT NOT NULL,
            symbol TEXT NOT NULL,
            market TEXT NOT NULL,
            side TEXT NOT NULL,
            price REAL NOT NULL,
            quantity REAL NOT NULL,
            cost_usdt REAL NOT NULL,
            signal_time TEXT NOT NULL,
            position_id INTEGER,
            pnl_usdt REAL,
            pnl_pct REAL,
            run_id TEXT,
            created_at TEXT NOT NULL,
            fee_usdt REAL DEFAULT 0,
            exchange_order_id TEXT,
            exchange TEXT NOT NULL DEFAULT 'binance'
        )
        """
    )
    # Shanghai 2026-04-01 = UTC evening 2026-03-31 / morning 2026-04-01
    rows = [
        (
            "binance_demo",
            "AAAUSDT",
            "spot",
            "sell",
            12.0,
            1.0,
            12.0,
            "2026-04-01T04:00:00+00:00",
            1,
            2.0,
            20.0,
            "live",
            "2026-04-01T04:00:00+00:00",
            0.0,
            "o2",
            "binance",
        ),
        (
            "binance_demo",
            "BBBUSDT",
            "spot",
            "sell",
            6.0,
            1.0,
            6.0,
            "2026-04-01T05:00:00+00:00",
            2,
            1.0,
            20.0,
            "live",
            "2026-04-01T05:00:00+00:00",
            0.0,
            "k2",
            "okx",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO trade_records (
            mode, symbol, market, side, price, quantity, cost_usdt, signal_time,
            position_id, pnl_usdt, pnl_pct, run_id, created_at, fee_usdt,
            exchange_order_id, exchange
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        rows,
    )
    conn.commit()


def test_daily_report_exchange_filter() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "t.db"
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        _seed_trades(conn)

        all_closes = fetch_sell_trades_for_day(
            conn, "2026-04-01", run_id="live", require_exchange_order=True
        )
        assert len(all_closes) == 2

        okx_only = fetch_sell_trades_for_day(
            conn,
            "2026-04-01",
            run_id="live",
            require_exchange_order=True,
            exchange="okx",
        )
        assert len(okx_only) == 1
        assert okx_only[0]["symbol"] == "BBBUSDT"

        bn_only = fetch_sell_trades_for_day(
            conn,
            "2026-04-01",
            run_id="live",
            require_exchange_order=True,
            exchange="binance",
        )
        assert len(bn_only) == 1
        assert bn_only[0]["symbol"] == "AAAUSDT"
        conn.close()


if __name__ == "__main__":
    test_venue_id_normalize()
    test_daily_report_exchange_filter()
    print("ok")
