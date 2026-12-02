"""DB exchange isolation: schema PK/unique + snapshot/report helpers."""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from analysis.daily_report import generate_and_save_daily_reports_all_venues
from analysis.db import Database


def test_schema_and_snapshots() -> None:
    with tempfile.TemporaryDirectory() as td:
        db = Database(Path(td) / "iso.db")
        with db.session() as conn:
            pk = Database._pk_cols(conn, "market_snapshots")
            assert pk == ["exchange", "symbol", "market"], pk
            report_pk = Database._pk_cols(conn, "daily_pnl_reports")
            assert report_pk == ["report_date", "exchange"], report_pk

            now = datetime.now(timezone.utc)
            db.bulk_upsert_market_snapshots(
                conn,
                [
                    {
                        "exchange": "binance",
                        "symbol": "BTCUSDT",
                        "market": "spot",
                        "price": 1.0,
                        "change_1m_pct": 0.1,
                        "change_5m_pct": 0.2,
                        "change_1h_pct": 0.3,
                        "change_24h_pct": 1.0,
                        "quote_volume_24h": 100.0,
                        "updated_at": now,
                    },
                    {
                        "exchange": "okx",
                        "symbol": "BTCUSDT",
                        "market": "spot",
                        "price": 2.0,
                        "change_1m_pct": 0.0,
                        "change_5m_pct": 0.0,
                        "change_1h_pct": 0.0,
                        "change_24h_pct": 2.0,
                        "quote_volume_24h": 50.0,
                        "updated_at": now,
                    },
                ],
            )
            bn = db.get_market_snapshots(conn, exchange="binance", limit=10)
            ox = db.get_market_snapshots(conn, exchange="okx", limit=10)
            assert len(bn) == 1 and float(bn[0]["price"]) == 1.0
            assert len(ox) == 1 and float(ox[0]["price"]) == 2.0

            db.insert_account_snapshot(
                conn,
                timestamp=now,
                balance_usdt=100.0,
                event="venue_equity",
                run_id="live",
                exchange="okx",
            )
            curve = db.get_balance_curve(conn, run_id="live", exchange="okx")
            assert len(curve) == 1
            assert float(curve[0]["balance_usdt"]) == 100.0

            # unique (exchange, exchange_order_id)
            db.insert_trade(
                conn,
                {
                    "mode": "binance_demo",
                    "symbol": "ETHUSDT",
                    "market": "spot",
                    "side": "buy",
                    "price": 1.0,
                    "quantity": 1.0,
                    "cost_usdt": 1.0,
                    "alert_type": None,
                    "alert_level": None,
                    "score": None,
                    "score_breakdown": None,
                    "signal_time": now.isoformat(),
                    "position_id": None,
                    "pnl_usdt": None,
                    "pnl_pct": None,
                    "run_id": "live",
                    "created_at": now.isoformat(),
                    "order_no": "BN-1",
                    "fee_usdt": 0,
                    "exchange_order_id": "oid-1",
                    "client_order_id": None,
                    "exchange": "binance",
                },
            )
            db.insert_trade(
                conn,
                {
                    "mode": "binance_demo",
                    "symbol": "ETHUSDT",
                    "market": "spot",
                    "side": "buy",
                    "price": 1.0,
                    "quantity": 1.0,
                    "cost_usdt": 1.0,
                    "alert_type": None,
                    "alert_level": None,
                    "score": None,
                    "score_breakdown": None,
                    "signal_time": now.isoformat(),
                    "position_id": None,
                    "pnl_usdt": None,
                    "pnl_pct": None,
                    "run_id": "live",
                    "created_at": now.isoformat(),
                    "order_no": "OK-1",
                    "fee_usdt": 0,
                    "exchange_order_id": "oid-1",  # same oid, different exchange OK
                    "client_order_id": None,
                    "exchange": "okx",
                },
            )

        generate_and_save_daily_reports_all_venues(db, "2099-01-01")
        with db.session() as conn:
            assert db.has_daily_report(conn, "2099-01-01", exchange="binance")
            assert db.has_daily_report(conn, "2099-01-01", exchange="okx")
            assert db.has_daily_report(conn, "2099-01-01", exchange="bitget")


def test_migrate_legacy_market_snapshots() -> None:
    """旧表 PK(symbol,market) 迁移到 (exchange,symbol,market)。"""
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "legacy.db"
        import sqlite3

        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE market_snapshots (
                symbol TEXT NOT NULL,
                market TEXT NOT NULL,
                price REAL NOT NULL,
                change_1m_pct REAL DEFAULT 0,
                change_5m_pct REAL DEFAULT 0,
                change_1h_pct REAL DEFAULT 0,
                change_24h_pct REAL DEFAULT 0,
                quote_volume_24h REAL DEFAULT 0,
                market_cap_usdt REAL,
                ath_price REAL,
                atl_price REAL,
                stats_updated_at TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (symbol, market)
            );
            INSERT INTO market_snapshots
              (symbol, market, price, updated_at)
              VALUES ('BTCUSDT', 'spot', 10, '2026-01-01T00:00:00Z');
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
                created_at TEXT NOT NULL
            );
            CREATE TABLE alert_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                market TEXT NOT NULL,
                alert_type TEXT NOT NULL,
                alert_level TEXT NOT NULL,
                signal_time TEXT NOT NULL
            );
            CREATE TABLE positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                market TEXT NOT NULL DEFAULT 'spot',
                entry_price REAL NOT NULL,
                entry_cost_usdt REAL NOT NULL,
                quantity REAL NOT NULL,
                peak_price REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                entry_time TEXT NOT NULL
            );
            CREATE TABLE account_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                balance_usdt REAL NOT NULL,
                event TEXT NOT NULL
            );
            CREATE TABLE daily_pnl_reports (
                report_date TEXT PRIMARY KEY,
                total_pnl_usdt REAL NOT NULL DEFAULT 0,
                closed_count INTEGER NOT NULL DEFAULT 0,
                win_count INTEGER NOT NULL DEFAULT 0,
                loss_count INTEGER NOT NULL DEFAULT 0,
                avg_pnl_pct REAL,
                avg_hold_hours REAL,
                generated_at TEXT NOT NULL,
                run_id TEXT
            );
            CREATE TABLE daily_pnl_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_date TEXT NOT NULL,
                symbol TEXT NOT NULL,
                pnl_usdt REAL
            );
            CREATE TABLE runtime_state (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE backtest_runs (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                market TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                initial_balance REAL NOT NULL,
                final_balance REAL NOT NULL,
                total_trades INTEGER NOT NULL,
                win_rate REAL,
                report_path TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.commit()
        conn.close()

        db = Database(path)
        with db.session() as conn:
            pk = Database._pk_cols(conn, "market_snapshots")
            assert pk == ["exchange", "symbol", "market"], pk
            row = conn.execute(
                "SELECT exchange, price FROM market_snapshots WHERE symbol='BTCUSDT'"
            ).fetchone()
            assert row["exchange"] == "binance"
            assert float(row["price"]) == 10.0
            assert Database._pk_cols(conn, "daily_pnl_reports") == [
                "report_date",
                "exchange",
            ]


if __name__ == "__main__":
    test_schema_and_snapshots()
    test_migrate_legacy_market_snapshots()
    print("ok")
