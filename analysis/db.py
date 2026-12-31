"""SQLite 持久化。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS account_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    balance_usdt REAL NOT NULL,
    event TEXT NOT NULL,
    trade_id INTEGER,
    run_id TEXT,
    delta_usdt REAL,
    wallet TEXT NOT NULL DEFAULT 'spot',
    exchange TEXT NOT NULL DEFAULT 'binance'
);

CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL DEFAULT 'spot',
    entry_price REAL NOT NULL,
    entry_cost_usdt REAL NOT NULL,
    quantity REAL NOT NULL,
    peak_price REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    entry_time TEXT NOT NULL,
    exit_time TEXT,
    run_id TEXT,
    position_side TEXT,
    leverage INTEGER,
    margin_type TEXT,
    margin_usdt REAL,
    liquidation_price REAL,
    funding_paid_usdt REAL DEFAULT 0,
    trough_price REAL,
    open_fee_usdt REAL DEFAULT 0,
    exchange_order_id TEXT,
    exchange TEXT NOT NULL DEFAULT 'binance'
);

CREATE TABLE IF NOT EXISTS wallet_transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_wallet TEXT NOT NULL,
    to_wallet TEXT NOT NULL,
    amount_usdt REAL NOT NULL,
    timestamp TEXT NOT NULL,
    run_id TEXT,
    exchange TEXT NOT NULL DEFAULT 'binance'
);

CREATE TABLE IF NOT EXISTS trade_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL,
    side TEXT NOT NULL,
    price REAL NOT NULL,
    quantity REAL NOT NULL,
    cost_usdt REAL NOT NULL,
    alert_type TEXT,
    alert_level TEXT,
    score REAL,
    score_breakdown TEXT,
    signal_time TEXT NOT NULL,
    position_id INTEGER,
    pnl_usdt REAL,
    pnl_pct REAL,
    run_id TEXT,
    created_at TEXT NOT NULL,
    order_no TEXT,
    fee_usdt REAL DEFAULT 0,
    exchange_order_id TEXT,
    client_order_id TEXT,
    exchange TEXT NOT NULL DEFAULT 'binance'
);

CREATE TABLE IF NOT EXISTS alert_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    alert_level TEXT NOT NULL,
    score REAL,
    price REAL,
    signal_time TEXT NOT NULL,
    message TEXT,
    score_breakdown TEXT,
    run_id TEXT,
    trade_order_no TEXT,
    alert_no TEXT,
    exchange TEXT NOT NULL DEFAULT 'binance',
    venues_seen TEXT,
    signal_source TEXT
);

CREATE TABLE IF NOT EXISTS backtest_runs (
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
    created_at TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'binance'
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_snapshots (
    exchange TEXT NOT NULL DEFAULT 'binance',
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
    PRIMARY KEY (exchange, symbol, market)
);

CREATE TABLE IF NOT EXISTS daily_pnl_reports (
    report_date TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'binance',
    total_pnl_usdt REAL NOT NULL DEFAULT 0,
    closed_count INTEGER NOT NULL DEFAULT 0,
    win_count INTEGER NOT NULL DEFAULT 0,
    loss_count INTEGER NOT NULL DEFAULT 0,
    avg_pnl_pct REAL,
    avg_hold_hours REAL,
    generated_at TEXT NOT NULL,
    run_id TEXT,
    PRIMARY KEY (report_date, exchange)
);

CREATE TABLE IF NOT EXISTS daily_pnl_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL,
    exchange TEXT NOT NULL DEFAULT 'binance',
    position_id INTEGER,
    symbol TEXT NOT NULL,
    buy_trade_id INTEGER,
    sell_trade_id INTEGER,
    buy_price REAL,
    sell_price REAL,
    buy_amount_usdt REAL,
    sell_amount_usdt REAL,
    buy_time TEXT,
    sell_time TEXT,
    buy_alert_type TEXT,
    sell_alert_type TEXT,
    buy_alert_level TEXT,
    sell_alert_level TEXT,
    buy_alert_no TEXT,
    sell_alert_no TEXT,
    buy_order_no TEXT,
    sell_order_no TEXT,
    pnl_usdt REAL,
    pnl_pct REAL,
    hold_hours REAL,
    fee_usdt REAL,
    peak_price REAL
);

CREATE TABLE IF NOT EXISTS strategy_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    event_time TEXT NOT NULL,
    event_type TEXT NOT NULL,
    symbol TEXT,
    market TEXT NOT NULL DEFAULT 'usdt_m',
    exchange TEXT NOT NULL DEFAULT 'binance',
    position_id INTEGER,
    side TEXT,
    alert_type TEXT,
    score REAL,
    price REAL,
    pnl_pct REAL,
    peak_pnl_pct REAL,
    close_pct REAL,
    level_key TEXT,
    reason TEXT,
    details_json TEXT,
    run_id TEXT
);

CREATE TABLE IF NOT EXISTS chart_labels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL DEFAULT 'usdt_m',
    exchange TEXT NOT NULL DEFAULT 'binance',
    interval TEXT NOT NULL,
    bar_time INTEGER NOT NULL,
    price REAL NOT NULL,
    side TEXT NOT NULL,
    quality TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

"""


class Database:
    def __init__(self, db_path: str | Path, *, query_only: bool = False) -> None:
        self.db_path = Path(db_path)
        self.query_only = query_only
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if query_only:
            if not self.db_path.exists():
                raise FileNotFoundError(f"Database not found: {self.db_path}")
            return
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        if self.query_only:
            conn.execute("PRAGMA query_only=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)
            conn.commit()

    def _migrate(self, conn: sqlite3.Connection) -> None:
        trade_cols = {row[1] for row in conn.execute("PRAGMA table_info(trade_records)")}
        if "order_no" not in trade_cols:
            conn.execute("ALTER TABLE trade_records ADD COLUMN order_no TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_trade_records_order_no ON trade_records(order_no)"
            )
        if "fee_usdt" not in trade_cols:
            conn.execute("ALTER TABLE trade_records ADD COLUMN fee_usdt REAL DEFAULT 0")
        if "exchange_order_id" not in trade_cols:
            conn.execute("ALTER TABLE trade_records ADD COLUMN exchange_order_id TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_trade_records_exchange_order_id "
                "ON trade_records(exchange_order_id)"
            )
        if "client_order_id" not in trade_cols:
            conn.execute("ALTER TABLE trade_records ADD COLUMN client_order_id TEXT")
        if "exchange" not in trade_cols:
            conn.execute(
                "ALTER TABLE trade_records ADD COLUMN exchange TEXT NOT NULL DEFAULT 'binance'"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_trade_records_exchange "
                "ON trade_records(exchange)"
            )
        alert_cols = {row[1] for row in conn.execute("PRAGMA table_info(alert_log)")}
        if "trade_order_no" not in alert_cols:
            conn.execute("ALTER TABLE alert_log ADD COLUMN trade_order_no TEXT")
        if "alert_no" not in alert_cols:
            conn.execute("ALTER TABLE alert_log ADD COLUMN alert_no TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_alert_log_alert_no ON alert_log(alert_no)"
            )
        if "exchange" not in alert_cols:
            conn.execute(
                "ALTER TABLE alert_log ADD COLUMN exchange TEXT NOT NULL DEFAULT 'binance'"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alert_log_exchange ON alert_log(exchange)"
            )
        if "venues_seen" not in alert_cols:
            conn.execute("ALTER TABLE alert_log ADD COLUMN venues_seen TEXT")
        if "signal_source" not in alert_cols:
            conn.execute("ALTER TABLE alert_log ADD COLUMN signal_source TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alert_log_signal_source "
                "ON alert_log(signal_source)"
            )
        snap_cols = {row[1] for row in conn.execute("PRAGMA table_info(market_snapshots)")}
        if "market_cap_usdt" not in snap_cols:
            conn.execute("ALTER TABLE market_snapshots ADD COLUMN market_cap_usdt REAL")
        if "ath_price" not in snap_cols:
            conn.execute("ALTER TABLE market_snapshots ADD COLUMN ath_price REAL")
        if "atl_price" not in snap_cols:
            conn.execute("ALTER TABLE market_snapshots ADD COLUMN atl_price REAL")
        if "stats_updated_at" not in snap_cols:
            conn.execute("ALTER TABLE market_snapshots ADD COLUMN stats_updated_at TEXT")
        if "change_1h_pct" not in snap_cols:
            conn.execute("ALTER TABLE market_snapshots ADD COLUMN change_1h_pct REAL DEFAULT 0")
        if "change_24h_pct" not in snap_cols:
            conn.execute("ALTER TABLE market_snapshots ADD COLUMN change_24h_pct REAL DEFAULT 0")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_market_snapshots_market_chg5m "
            "ON market_snapshots(market, change_5m_pct DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_market_snapshots_market_chg24 "
            "ON market_snapshots(market, change_24h_pct DESC)"
        )
        snap_cols = {row[1] for row in conn.execute("PRAGMA table_info(account_snapshots)")}
        if "run_id" not in snap_cols:
            conn.execute("ALTER TABLE account_snapshots ADD COLUMN run_id TEXT")
        if "trade_id" not in snap_cols:
            conn.execute("ALTER TABLE account_snapshots ADD COLUMN trade_id INTEGER")
        if "delta_usdt" not in snap_cols:
            conn.execute("ALTER TABLE account_snapshots ADD COLUMN delta_usdt REAL")
        if "wallet" not in snap_cols:
            conn.execute(
                "ALTER TABLE account_snapshots ADD COLUMN wallet TEXT NOT NULL DEFAULT 'spot'"
            )
            conn.execute(
                "UPDATE account_snapshots SET wallet='spot' WHERE wallet IS NULL OR wallet=''"
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_account_snapshots_run_wallet "
            "ON account_snapshots(run_id, wallet, id DESC)"
        )

        pos_cols = {row[1] for row in conn.execute("PRAGMA table_info(positions)")}
        for col, decl in (
            ("run_id", "TEXT"),
            ("exit_time", "TEXT"),
            ("position_side", "TEXT"),
            ("leverage", "INTEGER"),
            ("margin_type", "TEXT"),
            ("margin_usdt", "REAL"),
            ("liquidation_price", "REAL"),
            ("funding_paid_usdt", "REAL DEFAULT 0"),
            ("trough_price", "REAL"),
            ("open_fee_usdt", "REAL DEFAULT 0"),
            ("exchange_order_id", "TEXT"),
            ("exchange", "TEXT NOT NULL DEFAULT 'binance'"),
        ):
            if col not in pos_cols:
                conn.execute(f"ALTER TABLE positions ADD COLUMN {col} {decl}")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_positions_open_market "
            "ON positions(status, market, run_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_positions_exchange "
            "ON positions(exchange)"
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS wallet_transfers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                from_wallet TEXT NOT NULL,
                to_wallet TEXT NOT NULL,
                amount_usdt REAL NOT NULL,
                timestamp TEXT NOT NULL,
                run_id TEXT,
                exchange TEXT NOT NULL DEFAULT 'binance'
            )"""
        )
        self._migrate_exchange_isolation(conn)
        self._purge_legacy_spot_and_alt_venues(conn)
        self._backfill_order_numbers(conn)
        self._backfill_alert_numbers(conn)
        self._migrate_strategy_events(conn)
        self._migrate_chart_labels(conn)

    def _migrate_chart_labels(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS chart_labels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                market TEXT NOT NULL DEFAULT 'usdt_m',
                exchange TEXT NOT NULL DEFAULT 'binance',
                interval TEXT NOT NULL,
                bar_time INTEGER NOT NULL,
                price REAL NOT NULL,
                side TEXT NOT NULL,
                quality TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chart_labels_symbol "
            "ON chart_labels(symbol, exchange, bar_time DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chart_labels_created "
            "ON chart_labels(created_at DESC)"
        )

    def _migrate_strategy_events(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS strategy_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                event_time TEXT NOT NULL,
                event_type TEXT NOT NULL,
                symbol TEXT,
                market TEXT NOT NULL DEFAULT 'usdt_m',
                exchange TEXT NOT NULL DEFAULT 'binance',
                position_id INTEGER,
                side TEXT,
                alert_type TEXT,
                score REAL,
                price REAL,
                pnl_pct REAL,
                peak_pnl_pct REAL,
                close_pct REAL,
                level_key TEXT,
                reason TEXT,
                details_json TEXT,
                run_id TEXT
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_strategy_events_time "
            "ON strategy_events(event_time DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_strategy_events_symbol "
            "ON strategy_events(symbol, event_time DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_strategy_events_pos "
            "ON strategy_events(position_id, event_time DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_strategy_events_type "
            "ON strategy_events(event_type, event_time DESC)"
        )

    def _purge_legacy_spot_and_alt_venues(self, conn: sqlite3.Connection) -> None:
        """币安合约-only：清理本地现货行与 OKX/Bitget 行情残留。"""
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "positions" in tables:
            conn.execute(
                "DELETE FROM positions WHERE LOWER(COALESCE(market,''))='spot'"
            )
            conn.execute(
                "DELETE FROM positions WHERE LOWER(COALESCE(exchange,'')) IN ('okx','bitget')"
            )
        if "market_snapshots" in tables:
            conn.execute(
                "DELETE FROM market_snapshots WHERE LOWER(COALESCE(market,''))='spot'"
            )
            conn.execute(
                "DELETE FROM market_snapshots WHERE LOWER(COALESCE(exchange,'')) IN ('okx','bitget')"
            )
        if "account_snapshots" in tables:
            conn.execute(
                "DELETE FROM account_snapshots WHERE LOWER(COALESCE(wallet,''))='spot'"
            )
            conn.execute(
                "DELETE FROM account_snapshots WHERE LOWER(COALESCE(exchange,'')) IN ('okx','bitget')"
            )
        if "runtime_state" in tables:
            conn.execute(
                "DELETE FROM runtime_state WHERE key LIKE 'venue_spot_basis:%'"
            )
        if "trade_records" in tables:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(trade_records)")}
            if "market" in cols:
                conn.execute(
                    "DELETE FROM trade_records WHERE LOWER(COALESCE(market,''))='spot'"
                )
            if "exchange" in cols:
                conn.execute(
                    "DELETE FROM trade_records WHERE LOWER(COALESCE(exchange,'')) IN ('okx','bitget')"
                )
        if "alert_log" in tables:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(alert_log)")}
            if "market" in cols:
                conn.execute(
                    "DELETE FROM alert_log WHERE LOWER(COALESCE(market,''))='spot'"
                )
            if "alert_type" in cols:
                conn.execute(
                    "DELETE FROM alert_log WHERE UPPER(COALESCE(alert_type,''))='PUMP_SPOT'"
                )
        if "wallet_transfers" in tables:
            conn.execute(
                "DELETE FROM wallet_transfers WHERE LOWER(COALESCE(from_wallet,''))='spot' "
                "OR LOWER(COALESCE(to_wallet,''))='spot'"
            )
        if "backtest_runs" in tables:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(backtest_runs)")}
            if "market" in cols:
                conn.execute(
                    "DELETE FROM backtest_runs WHERE LOWER(COALESCE(market,''))='spot'"
                )
        # 孤儿日报条目：关联的买卖单已不在 trade_records
        if "daily_pnl_items" in tables and "trade_records" in tables:
            conn.execute(
                """DELETE FROM daily_pnl_items
                   WHERE buy_trade_id IS NOT NULL
                     AND buy_trade_id NOT IN (SELECT id FROM trade_records)"""
            )
            conn.execute(
                """DELETE FROM daily_pnl_items
                   WHERE sell_trade_id IS NOT NULL
                     AND sell_trade_id NOT IN (SELECT id FROM trade_records)"""
            )

    @staticmethod
    def _pk_cols(conn: sqlite3.Connection, table: str) -> list[str]:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        ranked = sorted(
            ((int(r[5]), str(r[1])) for r in rows if int(r[5] or 0) > 0),
            key=lambda x: x[0],
        )
        return [name for _, name in ranked]

    def _migrate_exchange_isolation(self, conn: sqlite3.Connection) -> None:
        """行情/日报/账户按 exchange 隔离；唯一约束带上交易所。"""
        # --- market_snapshots: PK (exchange, symbol, market) ---
        snap_cols = {row[1] for row in conn.execute("PRAGMA table_info(market_snapshots)")}
        snap_pk = self._pk_cols(conn, "market_snapshots")
        if "exchange" not in snap_cols or snap_pk != ["exchange", "symbol", "market"]:
            conn.execute("DROP TABLE IF EXISTS market_snapshots__ex")
            conn.execute(
                """CREATE TABLE market_snapshots__ex (
                    exchange TEXT NOT NULL DEFAULT 'binance',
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
                    PRIMARY KEY (exchange, symbol, market)
                )"""
            )
            if snap_cols:
                has_ex = "exchange" in snap_cols
                conn.execute(
                    f"""INSERT OR IGNORE INTO market_snapshots__ex
                        (exchange, symbol, market, price, change_1m_pct, change_5m_pct,
                         change_1h_pct, change_24h_pct, quote_volume_24h, market_cap_usdt,
                         ath_price, atl_price, stats_updated_at, updated_at)
                        SELECT {("'binance'" if not has_ex else "COALESCE(exchange,'binance')")},
                               symbol, market, price, change_1m_pct, change_5m_pct,
                               change_1h_pct, change_24h_pct, quote_volume_24h, market_cap_usdt,
                               ath_price, atl_price, stats_updated_at, updated_at
                        FROM market_snapshots"""
                )
            conn.execute("DROP TABLE IF EXISTS market_snapshots")
            conn.execute("ALTER TABLE market_snapshots__ex RENAME TO market_snapshots")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_market_snapshots_ex_market_chg5m "
            "ON market_snapshots(exchange, market, change_5m_pct DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_market_snapshots_ex_market_chg24 "
            "ON market_snapshots(exchange, market, change_24h_pct DESC)"
        )

        # --- daily_pnl_reports / items ---
        report_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(daily_pnl_reports)")
        }
        report_pk = self._pk_cols(conn, "daily_pnl_reports")
        if "exchange" not in report_cols or report_pk != ["report_date", "exchange"]:
            conn.execute("DROP TABLE IF EXISTS daily_pnl_reports__ex")
            conn.execute(
                """CREATE TABLE daily_pnl_reports__ex (
                    report_date TEXT NOT NULL,
                    exchange TEXT NOT NULL DEFAULT 'binance',
                    total_pnl_usdt REAL NOT NULL DEFAULT 0,
                    closed_count INTEGER NOT NULL DEFAULT 0,
                    win_count INTEGER NOT NULL DEFAULT 0,
                    loss_count INTEGER NOT NULL DEFAULT 0,
                    avg_pnl_pct REAL,
                    avg_hold_hours REAL,
                    generated_at TEXT NOT NULL,
                    run_id TEXT,
                    PRIMARY KEY (report_date, exchange)
                )"""
            )
            if report_cols:
                has_ex = "exchange" in report_cols
                conn.execute(
                    f"""INSERT OR IGNORE INTO daily_pnl_reports__ex
                        (report_date, exchange, total_pnl_usdt, closed_count, win_count,
                         loss_count, avg_pnl_pct, avg_hold_hours, generated_at, run_id)
                        SELECT report_date,
                               {("'binance'" if not has_ex else "COALESCE(exchange,'binance')")},
                               total_pnl_usdt, closed_count, win_count, loss_count,
                               avg_pnl_pct, avg_hold_hours, generated_at, run_id
                        FROM daily_pnl_reports"""
                )
            conn.execute("DROP TABLE IF EXISTS daily_pnl_reports")
            conn.execute("ALTER TABLE daily_pnl_reports__ex RENAME TO daily_pnl_reports")

        item_cols = {row[1] for row in conn.execute("PRAGMA table_info(daily_pnl_items)")}
        if "exchange" not in item_cols:
            conn.execute("DROP TABLE IF EXISTS daily_pnl_items__ex")
            conn.execute(
                """CREATE TABLE daily_pnl_items__ex (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_date TEXT NOT NULL,
                    exchange TEXT NOT NULL DEFAULT 'binance',
                    position_id INTEGER,
                    symbol TEXT NOT NULL,
                    buy_trade_id INTEGER,
                    sell_trade_id INTEGER,
                    buy_price REAL,
                    sell_price REAL,
                    buy_amount_usdt REAL,
                    sell_amount_usdt REAL,
                    buy_time TEXT,
                    sell_time TEXT,
                    buy_alert_type TEXT,
                    sell_alert_type TEXT,
                    buy_alert_level TEXT,
                    sell_alert_level TEXT,
                    buy_alert_no TEXT,
                    sell_alert_no TEXT,
                    buy_order_no TEXT,
                    sell_order_no TEXT,
                    pnl_usdt REAL,
                    pnl_pct REAL,
                    hold_hours REAL,
                    fee_usdt REAL,
                    peak_price REAL
                )"""
            )
            if item_cols:
                def _col(name: str, default: str = "NULL") -> str:
                    return name if name in item_cols else default

                conn.execute(
                    f"""INSERT INTO daily_pnl_items__ex
                       (report_date, exchange, position_id, symbol, buy_trade_id, sell_trade_id,
                        buy_price, sell_price, buy_amount_usdt, sell_amount_usdt,
                        buy_time, sell_time, buy_alert_type, sell_alert_type,
                        buy_alert_level, sell_alert_level, buy_alert_no, sell_alert_no,
                        buy_order_no, sell_order_no, pnl_usdt, pnl_pct, hold_hours,
                        fee_usdt, peak_price)
                       SELECT report_date, 'binance',
                              {_col('position_id')}, {_col('symbol', "''")},
                              {_col('buy_trade_id')}, {_col('sell_trade_id')},
                              {_col('buy_price')}, {_col('sell_price')},
                              {_col('buy_amount_usdt')}, {_col('sell_amount_usdt')},
                              {_col('buy_time')}, {_col('sell_time')},
                              {_col('buy_alert_type')}, {_col('sell_alert_type')},
                              {_col('buy_alert_level')}, {_col('sell_alert_level')},
                              {_col('buy_alert_no')}, {_col('sell_alert_no')},
                              {_col('buy_order_no')}, {_col('sell_order_no')},
                              {_col('pnl_usdt')}, {_col('pnl_pct')}, {_col('hold_hours')},
                              {_col('fee_usdt')}, {_col('peak_price')}
                       FROM daily_pnl_items"""
                )
            conn.execute("DROP TABLE IF EXISTS daily_pnl_items")
            conn.execute("ALTER TABLE daily_pnl_items__ex RENAME TO daily_pnl_items")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_daily_pnl_items_date_ex "
            "ON daily_pnl_items(report_date, exchange)"
        )

        # --- account_snapshots / wallet_transfers / backtest_runs ---
        acct_cols = {row[1] for row in conn.execute("PRAGMA table_info(account_snapshots)")}
        if "exchange" not in acct_cols:
            conn.execute(
                "ALTER TABLE account_snapshots ADD COLUMN exchange TEXT NOT NULL DEFAULT 'binance'"
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_account_snapshots_ex_run_wallet "
            "ON account_snapshots(exchange, run_id, wallet, id DESC)"
        )

        xfer_cols = {row[1] for row in conn.execute("PRAGMA table_info(wallet_transfers)")}
        if "exchange" not in xfer_cols:
            conn.execute(
                "ALTER TABLE wallet_transfers ADD COLUMN exchange TEXT NOT NULL DEFAULT 'binance'"
            )

        bt_cols = {row[1] for row in conn.execute("PRAGMA table_info(backtest_runs)")}
        if "exchange" not in bt_cols:
            conn.execute(
                "ALTER TABLE backtest_runs ADD COLUMN exchange TEXT NOT NULL DEFAULT 'binance'"
            )

        # --- unique indexes scoped by exchange ---
        conn.execute("DROP INDEX IF EXISTS idx_trade_records_exchange_order_id")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_trade_records_ex_order_id "
            "ON trade_records(exchange, exchange_order_id) "
            "WHERE exchange_order_id IS NOT NULL AND TRIM(CAST(exchange_order_id AS TEXT)) != ''"
        )
        # order_no / alert_no：全局唯一改为 (exchange, …)
        conn.execute("DROP INDEX IF EXISTS idx_trade_records_order_no")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_trade_records_ex_order_no "
            "ON trade_records(exchange, order_no) "
            "WHERE order_no IS NOT NULL AND TRIM(order_no) != ''"
        )
        conn.execute("DROP INDEX IF EXISTS idx_alert_log_alert_no")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_alert_log_ex_alert_no "
            "ON alert_log(exchange, alert_no) "
            "WHERE alert_no IS NOT NULL AND TRIM(alert_no) != ''"
        )
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_open_ex_symbol "
                "ON positions(exchange, market, symbol, IFNULL(position_side, ''), IFNULL(run_id, '')) "
                "WHERE status='open'"
            )
        except sqlite3.IntegrityError:
            # 历史脏数据：同所同币开仓重复时跳过，不阻断迁移
            pass

    def _backfill_alert_numbers(self, conn: sqlite3.Connection) -> None:
        from trading.order_no import make_alert_no

        rows = conn.execute("SELECT id, symbol, signal_time, alert_no FROM alert_log").fetchall()
        for row in rows:
            try:
                ts = datetime.fromisoformat(row["signal_time"])
            except ValueError:
                continue
            alert_no = make_alert_no(row["symbol"], ts)
            if row["alert_no"] != alert_no:
                conn.execute("UPDATE alert_log SET alert_no=? WHERE id=?", (alert_no, row["id"]))

    def _backfill_order_numbers(self, conn: sqlite3.Connection) -> None:
        from trading.order_no import make_order_no

        rows = conn.execute(
            "SELECT id, side, symbol, signal_time, order_no FROM trade_records"
        ).fetchall()
        for row in rows:
            try:
                ts = datetime.fromisoformat(row["signal_time"])
            except ValueError:
                continue
            order_no = make_order_no(row["side"], row["symbol"], ts)
            if row["order_no"] != order_no:
                conn.execute("UPDATE trade_records SET order_no=? WHERE id=?", (order_no, row["id"]))
        conn.execute(
            """UPDATE alert_log
               SET trade_order_no = (
                 SELECT t.order_no FROM trade_records t
                 WHERE t.symbol = alert_log.symbol
                   AND t.side = 'buy'
                   AND t.signal_time = alert_log.signal_time
                 LIMIT 1
               )
               WHERE EXISTS (
                 SELECT 1 FROM trade_records t
                 WHERE t.symbol = alert_log.symbol
                   AND t.side = 'buy'
                   AND t.signal_time = alert_log.signal_time
               )"""
        )

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def insert_account_snapshot(
        self,
        conn: sqlite3.Connection,
        *,
        timestamp: datetime,
        balance_usdt: float,
        event: str,
        trade_id: int | None = None,
        run_id: str | None = None,
        delta_usdt: float | None = None,
        wallet: str = "spot",
        exchange: str = "binance",
    ) -> None:
        conn.execute(
            """INSERT INTO account_snapshots
               (timestamp, balance_usdt, event, trade_id, run_id, delta_usdt, wallet, exchange)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                timestamp.isoformat(),
                balance_usdt,
                event,
                trade_id,
                run_id,
                delta_usdt,
                wallet or "spot",
                (exchange or "binance").lower(),
            ),
        )

    def insert_transfer(self, conn: sqlite3.Connection, record: dict[str, Any]) -> int:
        cur = conn.execute(
            """INSERT INTO wallet_transfers
               (from_wallet, to_wallet, amount_usdt, timestamp, run_id, exchange)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                record["from_wallet"],
                record["to_wallet"],
                record["amount_usdt"],
                record["timestamp"],
                record.get("run_id"),
                str(record.get("exchange") or "binance").lower(),
            ),
        )
        return int(cur.lastrowid)

    def get_transfers(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str = "live",
        limit: int = 50,
        exchange: str | None = None,
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM wallet_transfers WHERE run_id=?"
        params: list[Any] = [run_id]
        if exchange and exchange not in ("all", ""):
            sql += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return conn.execute(sql, params).fetchall()

    def sum_cash_adjustments(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str = "live",
        since: str | None = None,
        wallet: str = "usdt_m",
        exchange: str = "binance",
    ) -> float:
        sql = """SELECT COALESCE(SUM(delta_usdt), 0) AS total
                 FROM account_snapshots
                 WHERE run_id=? AND event IN ('deposit', 'withdraw')
                   AND COALESCE(wallet, 'usdt_m')=?
                   AND LOWER(COALESCE(exchange, 'binance'))=?"""
        params: list[Any] = [run_id, wallet or "usdt_m", (exchange or "binance").lower()]
        if since:
            sql += " AND timestamp >= ?"
            params.append(since)
        row = conn.execute(sql, params).fetchone()
        return float(row["total"] or 0)

    def insert_strategy_event(
        self,
        conn: sqlite3.Connection,
        event: dict[str, Any],
    ) -> int:
        cur = conn.execute(
            """INSERT INTO strategy_events
               (created_at, event_time, event_type, symbol, market, exchange,
                position_id, side, alert_type, score, price, pnl_pct, peak_pnl_pct,
                close_pct, level_key, reason, details_json, run_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                datetime.utcnow().isoformat(),
                event.get("event_time") or datetime.utcnow().isoformat(),
                str(event.get("event_type") or "unknown"),
                event.get("symbol"),
                event.get("market") or "usdt_m",
                str(event.get("exchange") or "binance").lower(),
                event.get("position_id"),
                event.get("side"),
                event.get("alert_type"),
                event.get("score"),
                event.get("price"),
                event.get("pnl_pct"),
                event.get("peak_pnl_pct"),
                event.get("close_pct"),
                event.get("level_key"),
                event.get("reason"),
                json.dumps(event.get("details") or {}, ensure_ascii=False),
                event.get("run_id"),
            ),
        )
        return int(cur.lastrowid)

    def get_strategy_events(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str | None = None,
        position_id: int | None = None,
        event_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        q = "SELECT * FROM strategy_events WHERE 1=1"
        params: list[Any] = []
        if symbol:
            q += " AND symbol=?"
            params.append(symbol)
        if position_id is not None:
            q += " AND position_id=?"
            params.append(int(position_id))
        if event_type:
            q += " AND event_type=?"
            params.append(event_type)
        q += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([int(limit), int(offset)])
        return list(conn.execute(q, params).fetchall())

    def insert_trade(
        self,
        conn: sqlite3.Connection,
        record: dict[str, Any],
    ) -> int:
        cur = conn.execute(
            """INSERT INTO trade_records
               (mode, symbol, market, side, price, quantity, cost_usdt,
                alert_type, alert_level, score, score_breakdown, signal_time,
                position_id, pnl_usdt, pnl_pct, run_id, created_at, order_no, fee_usdt,
                exchange_order_id, client_order_id, exchange)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record["mode"],
                record["symbol"],
                record["market"],
                record["side"],
                record["price"],
                record["quantity"],
                record["cost_usdt"],
                record.get("alert_type"),
                record.get("alert_level"),
                record.get("score"),
                json.dumps(record.get("score_breakdown", {})),
                record["signal_time"],
                record.get("position_id"),
                record.get("pnl_usdt"),
                record.get("pnl_pct"),
                record.get("run_id"),
                datetime.utcnow().isoformat(),
                record.get("order_no"),
                record.get("fee_usdt", 0),
                str(record["exchange_order_id"])
                if record.get("exchange_order_id") is not None
                else None,
                record.get("client_order_id"),
                str(record.get("exchange") or "binance").lower(),
            ),
        )
        return int(cur.lastrowid)

    def insert_position(self, conn: sqlite3.Connection, pos: dict[str, Any]) -> int:
        cur = conn.execute(
            """INSERT INTO positions
               (symbol, market, entry_price, entry_cost_usdt, quantity, peak_price,
                status, entry_time, run_id, position_side, leverage, margin_type,
                margin_usdt, liquidation_price, funding_paid_usdt, trough_price,
                open_fee_usdt, exchange_order_id, exchange)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pos["symbol"],
                pos.get("market", "spot"),
                pos["entry_price"],
                pos["entry_cost_usdt"],
                pos["quantity"],
                pos["peak_price"],
                pos.get("status", "open"),
                pos["entry_time"],
                pos.get("run_id"),
                pos.get("position_side"),
                pos.get("leverage"),
                pos.get("margin_type"),
                pos.get("margin_usdt"),
                pos.get("liquidation_price"),
                pos.get("funding_paid_usdt", 0.0),
                pos.get("trough_price"),
                pos.get("open_fee_usdt", 0.0),
                str(pos["exchange_order_id"])
                if pos.get("exchange_order_id") is not None
                else None,
                str(pos.get("exchange") or "binance").lower(),
            ),
        )
        return int(cur.lastrowid)

    def wipe_trading_data(
        self,
        conn: sqlite3.Connection,
        *,
        keep_alerts: bool = True,
        keep_market_snapshots: bool = True,
    ) -> dict[str, int]:
        """清空本地开单/持仓/钱包快照（切换币安 Demo 时用）。

        默认保留告警日志与行情快照；会清空 alert 上的成交关联。
        """
        counts: dict[str, int] = {}

        def _count(table: str) -> int:
            row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            return int(row["n"] if row else 0)

        for table in (
            "trade_records",
            "positions",
            "account_snapshots",
            "wallet_transfers",
            "daily_pnl_items",
            "daily_pnl_reports",
            "strategy_events",
        ):
            try:
                counts[table] = _count(table)
                conn.execute(f"DELETE FROM {table}")
            except sqlite3.OperationalError:
                # 旧库尚未 migrate 出 strategy_events
                pass

        if not keep_alerts:
            counts["alert_log"] = _count("alert_log")
            conn.execute("DELETE FROM alert_log")
        else:
            conn.execute("UPDATE alert_log SET trade_order_no=NULL")

        if not keep_market_snapshots:
            counts["market_snapshots"] = _count("market_snapshots")
            conn.execute("DELETE FROM market_snapshots")

        # 交易相关 runtime 状态
        for key in (
            "paper_locks",
            "futures_funding",
            "futures_pump_store",
            "monitor_stats",
        ):
            conn.execute("DELETE FROM runtime_state WHERE key=?", (key,))

        return counts

    def close_position(
        self,
        conn: sqlite3.Connection,
        position_id: int,
        exit_time: datetime,
    ) -> None:
        conn.execute(
            "UPDATE positions SET status='closed', exit_time=? WHERE id=?",
            (exit_time.isoformat(), position_id),
        )

    def update_position_size(
        self,
        conn: sqlite3.Connection,
        position_id: int,
        *,
        quantity: float,
        entry_cost_usdt: float,
    ) -> None:
        conn.execute(
            """UPDATE positions SET quantity=?, entry_cost_usdt=?
               WHERE id=? AND status='open'""",
            (quantity, entry_cost_usdt, position_id),
        )

    def get_position_by_id(
        self, conn: sqlite3.Connection, position_id: int
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM positions WHERE id=? LIMIT 1",
            (position_id,),
        ).fetchone()

    def insert_alert(self, conn: sqlite3.Connection, alert: dict[str, Any]) -> int:
        from trading.order_no import make_alert_no

        signal_time_raw = alert["signal_time"]
        if isinstance(signal_time_raw, datetime):
            signal_ts = signal_time_raw
            signal_time = signal_time_raw.isoformat()
        else:
            signal_time = str(signal_time_raw)
            signal_ts = datetime.fromisoformat(signal_time.replace("Z", "+00:00"))
        alert_no = alert.get("alert_no") or make_alert_no(alert["symbol"], signal_ts)

        venues_seen = alert.get("venues_seen") or []
        if isinstance(venues_seen, list):
            venues_seen_s = json.dumps(venues_seen)
        else:
            venues_seen_s = str(venues_seen)
        from core.signal_sources import infer_signal_source

        signal_source = str(alert.get("signal_source") or "").strip() or infer_signal_source(
            str(alert.get("alert_type") or "")
        )
        cur = conn.execute(
            """INSERT INTO alert_log
               (symbol, market, alert_type, alert_level, score, price,
                signal_time, message, score_breakdown, run_id, trade_order_no, alert_no,
                exchange, venues_seen, signal_source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                alert["symbol"],
                alert["market"],
                alert["alert_type"],
                alert["alert_level"],
                alert.get("score"),
                alert.get("price"),
                signal_time,
                alert.get("message"),
                json.dumps(alert.get("score_breakdown", {})),
                alert.get("run_id"),
                alert.get("trade_order_no"),
                alert_no,
                str(alert.get("exchange") or "binance").lower(),
                venues_seen_s,
                signal_source,
            ),
        )
        return int(cur.lastrowid)

    def link_alert_trade(self, conn: sqlite3.Connection, alert_id: int, order_no: str) -> None:
        conn.execute(
            "UPDATE alert_log SET trade_order_no=? WHERE id=?",
            (order_no, alert_id),
        )

    def get_open_positions(
        self,
        conn: sqlite3.Connection,
        run_id: str | None = None,
        *,
        market: str | None = None,
        exchange: str | None = None,
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM positions WHERE status='open'"
        params: list[Any] = []
        if run_id:
            sql += " AND run_id=?"
            params.append(run_id)
        if market:
            sql += " AND market=?"
            params.append(market)
        if exchange and exchange not in ("all", ""):
            sql += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        return conn.execute(sql, params).fetchall()

    def get_balance_from_snapshots(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        *,
        wallet: str = "spot",
        exchange: str = "binance",
    ) -> float | None:
        w = wallet or "spot"
        cur = conn.execute(
            """SELECT balance_usdt FROM account_snapshots
               WHERE run_id=? AND COALESCE(wallet, 'spot')=?
                 AND LOWER(COALESCE(exchange, 'binance'))=?
               ORDER BY id DESC LIMIT 1""",
            (run_id, w, (exchange or "binance").lower()),
        )
        row = cur.fetchone()
        return float(row["balance_usdt"]) if row else None

    def lock_for_write(self, conn: sqlite3.Connection) -> None:
        """提前取得写锁，让随后的「读后写」在同一事务内保持原子。"""
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")

    def get_runtime_state(self, conn: sqlite3.Connection, key: str) -> Any | None:
        cur = conn.execute("SELECT value_json FROM runtime_state WHERE key=?", (key,))
        row = cur.fetchone()
        if not row:
            return None
        return json.loads(row["value_json"])

    def set_runtime_state(self, conn: sqlite3.Connection, key: str, value: Any) -> None:
        conn.execute(
            """INSERT INTO runtime_state (key, value_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
            (key, json.dumps(value), datetime.utcnow().isoformat()),
        )

    def upsert_market_snapshot(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str,
        market: str,
        price: float,
        change_1m_pct: float,
        change_5m_pct: float,
        change_1h_pct: float,
        change_24h_pct: float,
        quote_volume_24h: float,
        updated_at: datetime,
        exchange: str = "binance",
    ) -> None:
        ex = (exchange or "binance").lower()
        conn.execute(
            """INSERT INTO market_snapshots
               (exchange, symbol, market, price, change_1m_pct, change_5m_pct, change_1h_pct,
                change_24h_pct, quote_volume_24h, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(exchange, symbol, market) DO UPDATE SET
                 price=excluded.price,
                 change_1m_pct=excluded.change_1m_pct,
                 change_5m_pct=excluded.change_5m_pct,
                 change_1h_pct=excluded.change_1h_pct,
                 change_24h_pct=excluded.change_24h_pct,
                 quote_volume_24h=excluded.quote_volume_24h,
                 updated_at=excluded.updated_at""",
            (
                ex,
                symbol,
                market,
                price,
                change_1m_pct,
                change_5m_pct,
                change_1h_pct,
                change_24h_pct,
                quote_volume_24h,
                updated_at.isoformat(),
            ),
        )

    def bulk_upsert_market_snapshots(
        self,
        conn: sqlite3.Connection,
        rows: list[dict[str, Any]],
    ) -> int:
        if not rows:
            return 0
        conn.executemany(
            """INSERT INTO market_snapshots
               (exchange, symbol, market, price, change_1m_pct, change_5m_pct, change_1h_pct,
                change_24h_pct, quote_volume_24h, updated_at, market_cap_usdt)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(exchange, symbol, market) DO UPDATE SET
                 price=excluded.price,
                 change_1m_pct=excluded.change_1m_pct,
                 change_5m_pct=excluded.change_5m_pct,
                 change_1h_pct=excluded.change_1h_pct,
                 change_24h_pct=excluded.change_24h_pct,
                 quote_volume_24h=excluded.quote_volume_24h,
                 updated_at=excluded.updated_at,
                 market_cap_usdt=COALESCE(excluded.market_cap_usdt, market_snapshots.market_cap_usdt)""",
            [
                (
                    str(r.get("exchange") or "binance").lower(),
                    r["symbol"],
                    r["market"],
                    r["price"],
                    r["change_1m_pct"],
                    r["change_5m_pct"],
                    r["change_1h_pct"],
                    r.get("change_24h_pct", 0.0),
                    r["quote_volume_24h"],
                    r["updated_at"].isoformat()
                    if hasattr(r["updated_at"], "isoformat")
                    else r["updated_at"],
                    r.get("market_cap_usdt"),
                )
                for r in rows
            ],
        )
        return len(rows)

    def list_market_snapshots_for_stats(
        self,
        conn: sqlite3.Connection,
        *,
        market: str = "spot",
        limit: int = 150,
        exchange: str = "binance",
    ) -> list[str]:
        """按 24h 成交额取 Top N，用于 ATH/市值 enrich（避免全量几千次 REST）。"""
        cur = conn.execute(
            """SELECT symbol FROM market_snapshots
               WHERE exchange=? AND market=?
               ORDER BY quote_volume_24h DESC
               LIMIT ?""",
            ((exchange or "binance").lower(), market, limit),
        )
        return [str(r["symbol"]) for r in cur.fetchall()]

    def get_market_snapshots(
        self,
        conn: sqlite3.Connection,
        *,
        limit: int = 50,
        order_by: str = "change_24h_pct",
        market: str = "spot",
        min_quote_volume_24h: float | None = None,
        exchange: str = "binance",
    ) -> list[sqlite3.Row]:
        allowed = {"change_5m_pct", "change_1h_pct", "change_24h_pct", "change_1m_pct", "updated_at"}
        col = order_by if order_by in allowed else "change_24h_pct"
        where = ["exchange=?", "market=?"]
        params: list[Any] = [(exchange or "binance").lower(), market]
        if min_quote_volume_24h is not None:
            where.append("quote_volume_24h >= ?")
            params.append(min_quote_volume_24h)
        params.append(limit)
        cur = conn.execute(
            f"""SELECT * FROM market_snapshots
                WHERE {' AND '.join(where)}
                ORDER BY {col} DESC LIMIT ?""",
            params,
        )
        return cur.fetchall()

    def delete_market_snapshots_not_in(
        self,
        conn: sqlite3.Connection,
        symbols: set[str] | frozenset[str],
        *,
        market: str = "spot",
        exchange: str = "binance",
    ) -> int:
        if not symbols:
            return 0
        existing = self.list_market_snapshot_symbols(
            conn, market=market, exchange=exchange
        )
        stale = [sym for sym in existing if sym not in symbols]
        if not stale:
            return 0
        placeholders = ",".join("?" * len(stale))
        cur = conn.execute(
            f"DELETE FROM market_snapshots WHERE exchange=? AND market=? AND symbol IN ({placeholders})",
            [(exchange or "binance").lower(), market, *stale],
        )
        return cur.rowcount

    @staticmethod
    def _market_snapshot_sort(order_by: str, order_dir: str) -> tuple[str, str]:
        allowed = {
            "change_5m_pct",
            "change_1h_pct",
            "change_24h_pct",
            "change_1m_pct",
            "symbol",
            "quote_volume_24h",
            "price",
            "market_cap_usdt",
            "ath_price",
            "atl_price",
            "updated_at",
        }
        col = order_by if order_by in allowed else "change_5m_pct"
        desc_default = col in {
            "change_5m_pct",
            "change_1h_pct",
            "change_24h_pct",
            "change_1m_pct",
            "quote_volume_24h",
            "market_cap_usdt",
            "price",
            "ath_price",
        }
        reverse = order_dir != "asc" if order_dir in ("asc", "desc") else desc_default
        direction = "DESC" if reverse else "ASC"
        return col, direction

    @staticmethod
    def _market_snapshot_filters(
        *,
        tab: str,
        search: str,
        min_quote_volume_24h: float | None,
    ) -> tuple[str, list[Any]]:
        from core.market_sectors import (
            CAP_MAINSTREAM_USD,
            CAP_SMALL_USD,
            HOT_MIN_24H_PCT,
        )

        clauses: list[str] = []
        params: list[Any] = []
        if tab == "small_cap":
            clauses.append("market_cap_usdt > 0 AND market_cap_usdt < ?")
            params.append(CAP_SMALL_USD)
        elif tab == "mainstream":
            clauses.append("market_cap_usdt >= ?")
            params.append(CAP_MAINSTREAM_USD)
        elif tab == "hot":
            clauses.append("change_24h_pct >= ?")
            params.append(HOT_MIN_24H_PCT)
        needle = search.strip().upper()
        if needle:
            clauses.append("(UPPER(symbol) LIKE ? OR UPPER(REPLACE(symbol, 'USDT', '')) LIKE ?)")
            params.extend([f"%{needle}%", f"%{needle}%"])
        if min_quote_volume_24h is not None and min_quote_volume_24h > 0:
            clauses.append("quote_volume_24h >= ?")
            params.append(min_quote_volume_24h)
        if not clauses:
            return "", []
        return " AND ".join(clauses), params

    def count_market_snapshots_filtered(
        self,
        conn: sqlite3.Connection,
        *,
        market: str = "spot",
        tab: str = "all",
        search: str = "",
        min_quote_volume_24h: float | None = None,
        exchange: str = "binance",
    ) -> int:
        extra, params = self._market_snapshot_filters(
            tab=tab,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
        )
        where = ["exchange=?", "market=?"]
        qparams: list[Any] = [(exchange or "binance").lower(), market]
        if extra:
            where.append(extra)
            qparams.extend(params)
        sql = f"SELECT COUNT(*) AS n FROM market_snapshots WHERE {' AND '.join(where)}"
        return int(conn.execute(sql, qparams).fetchone()["n"])

    def list_market_snapshots_paged(
        self,
        conn: sqlite3.Connection,
        *,
        market: str = "spot",
        tab: str = "all",
        order_by: str = "change_5m_pct",
        order_dir: str = "desc",
        limit: int = 50,
        offset: int = 0,
        search: str = "",
        min_quote_volume_24h: float | None = None,
        exchange: str = "binance",
    ) -> list[sqlite3.Row]:
        col, direction = self._market_snapshot_sort(order_by, order_dir)
        extra, params = self._market_snapshot_filters(
            tab=tab,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
        )
        where = ["exchange=?", "market=?"]
        qparams: list[Any] = [(exchange or "binance").lower(), market]
        if extra:
            where.append(extra)
            qparams.extend(params)
        qparams.extend([limit, offset])
        sql = f"""SELECT * FROM market_snapshots
                  WHERE {' AND '.join(where)}
                  ORDER BY {col} {direction}, symbol ASC
                  LIMIT ? OFFSET ?"""
        return conn.execute(sql, qparams).fetchall()

    def list_market_snapshots(
        self,
        conn: sqlite3.Connection,
        *,
        market: str = "spot",
        order_by: str = "change_5m_pct",
        exchange: str = "binance",
    ) -> list[sqlite3.Row]:
        allowed = {
            "change_5m_pct",
            "change_1h_pct",
            "change_24h_pct",
            "change_1m_pct",
            "symbol",
            "quote_volume_24h",
            "price",
            "market_cap_usdt",
            "ath_price",
            "atl_price",
            "updated_at",
        }
        col = order_by if order_by in allowed else "change_5m_pct"
        direction = "DESC" if col in (
            "change_5m_pct",
            "change_1h_pct",
            "change_24h_pct",
            "change_1m_pct",
            "quote_volume_24h",
            "market_cap_usdt",
            "price",
            "ath_price",
        ) else "ASC"
        cur = conn.execute(
            f"""SELECT * FROM market_snapshots
                WHERE exchange=? AND market=?
                ORDER BY {col} {direction}, symbol ASC""",
            ((exchange or "binance").lower(), market),
        )
        return cur.fetchall()

    def list_market_snapshot_symbols(
        self,
        conn: sqlite3.Connection,
        *,
        market: str = "spot",
        exchange: str = "binance",
    ) -> list[str]:
        cur = conn.execute(
            "SELECT symbol FROM market_snapshots WHERE exchange=? AND market=? ORDER BY symbol",
            ((exchange or "binance").lower(), market),
        )
        return [str(r["symbol"]) for r in cur.fetchall()]

    def update_market_stats(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str,
        market: str,
        market_cap_usdt: float | None,
        ath_price: float | None,
        atl_price: float | None,
        stats_updated_at: datetime,
        exchange: str = "binance",
    ) -> None:
        conn.execute(
            """UPDATE market_snapshots
               SET market_cap_usdt=?, ath_price=?, atl_price=?, stats_updated_at=?
               WHERE exchange=? AND symbol=? AND market=?""",
            (
                market_cap_usdt,
                ath_price,
                atl_price,
                stats_updated_at.isoformat(),
                (exchange or "binance").lower(),
                symbol,
                market,
            ),
        )

    def update_position_peak(self, conn: sqlite3.Connection, position_id: int, peak_price: float) -> None:
        conn.execute(
            "UPDATE positions SET peak_price=? WHERE id=? AND status='open'",
            (peak_price, position_id),
        )

    def update_position_trough(
        self, conn: sqlite3.Connection, position_id: int, trough_price: float
    ) -> None:
        conn.execute(
            "UPDATE positions SET trough_price=? WHERE id=? AND status='open'",
            (trough_price, position_id),
        )

    def update_position_futures_fields(
        self,
        conn: sqlite3.Connection,
        position_id: int,
        **fields: Any,
    ) -> None:
        allowed = {
            "margin_usdt",
            "open_fee_usdt",
            "funding_paid_usdt",
            "liquidation_price",
            "leverage",
            "margin_type",
            "position_side",
            "trough_price",
            "peak_price",
        }
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        values = list(updates.values()) + [position_id]
        conn.execute(
            f"UPDATE positions SET {sets} WHERE id=? AND status='open'",
            values,
        )

    @staticmethod
    def _alert_date_range_sql(
        *,
        start_date: str | None,
        end_date: str | None,
    ) -> tuple[str, list[Any]]:
        """北京日用 UTC 区间过滤，避免 date()/julianday 全表扫。"""
        from core.timezone_util import shanghai_day_utc_iso_bounds

        clauses: list[str] = []
        params: list[Any] = []
        if start_date:
            start_utc, _ = shanghai_day_utc_iso_bounds(start_date)
            clauses.append("signal_time >= ?")
            params.append(start_utc)
        if end_date:
            _, end_utc = shanghai_day_utc_iso_bounds(end_date)
            clauses.append("signal_time < ?")
            params.append(end_utc)
        if not clauses:
            return "", []
        return " AND " + " AND ".join(clauses), params

    def count_alerts(
        self,
        conn: sqlite3.Connection,
        *,
        level: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        exclude_spot: bool = True,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> int:
        q = "SELECT COUNT(*) AS n FROM alert_log WHERE 1=1"
        params: list[Any] = []
        if level:
            q += " AND alert_level=?"
            params.append(level)
        if symbol:
            q += " AND symbol=?"
            params.append(symbol)
        if exchange and exchange not in ("all", ""):
            q += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        if exclude_spot:
            q += (
                " AND LOWER(COALESCE(market,''))!='spot'"
                " AND UPPER(COALESCE(alert_type,''))!='PUMP_SPOT'"
            )
        range_sql, range_params = self._alert_date_range_sql(
            start_date=start_date, end_date=end_date
        )
        q += range_sql
        params.extend(range_params)
        row = conn.execute(q, params).fetchone()
        return int(row["n"]) if row else 0

    def get_recent_alerts(
        self,
        conn: sqlite3.Connection,
        *,
        limit: int = 50,
        offset: int = 0,
        level: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        exclude_spot: bool = True,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[sqlite3.Row]:
        q = "SELECT * FROM alert_log WHERE 1=1"
        params: list[Any] = []
        if level:
            q += " AND alert_level=?"
            params.append(level)
        if symbol:
            q += " AND symbol=?"
            params.append(symbol)
        if exchange and exchange not in ("all", ""):
            q += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        if exclude_spot:
            q += (
                " AND LOWER(COALESCE(market,''))!='spot'"
                " AND UPPER(COALESCE(alert_type,''))!='PUMP_SPOT'"
            )
        range_sql, range_params = self._alert_date_range_sql(
            start_date=start_date, end_date=end_date
        )
        q += range_sql
        params.extend(range_params)
        # id 自增近似时间序，走主键索引；避免 julianday(全表表达式) 拖垮总览
        q += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        return conn.execute(q, params).fetchall()

    # 看板默认可见的成交 mode（含 OKX/Bitget 所内实下的 mode=venue）
    DEFAULT_TRADE_MODES: tuple[str, ...] = (
        "paper",
        "binance_demo",
        "live",
        "live_futures",
        "venue",
    )

    @staticmethod
    def _trade_mode_clause(
        *,
        mode: str | None = None,
        modes: list[str] | tuple[str, ...] | None = None,
    ) -> tuple[str, list[Any]]:
        """Dashboard 默认包含 paper + Demo/实盘 + 多所 venue；勿只查 paper。"""
        defaults = list(Database.DEFAULT_TRADE_MODES)
        if modes is not None:
            use = [str(m) for m in modes if m]
        elif mode:
            use = [str(mode)]
        else:
            use = defaults
        if not use:
            use = defaults
        placeholders = ",".join("?" for _ in use)
        return f"mode IN ({placeholders})", use

    def _trades_filter_clause(
        self,
        *,
        symbol: str | None = None,
        mode: str | None = None,
        modes: list[str] | tuple[str, ...] | None = None,
        market: str | None = None,
        exchange: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> tuple[str, list[Any]]:
        """交易记录筛选：mode + 可选币种 / 市场 / 交易所 / 北京日期区间。"""
        from core.timezone_util import sqlite_shanghai_date

        mode_sql, mode_params = self._trade_mode_clause(mode=mode, modes=modes)
        q = f"{mode_sql}"
        params: list[Any] = list(mode_params)
        if symbol:
            sym = str(symbol).strip().upper()
            if sym and not sym.endswith("USDT") and sym not in ("USDT", "USDT-M"):
                sym = f"{sym}USDT"
            if sym:
                q += " AND UPPER(symbol)=?"
                params.append(sym)
        if market:
            q += " AND market=?"
            params.append(market)
        if exchange and exchange not in ("all", ""):
            q += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        sh_date = sqlite_shanghai_date("signal_time")
        if start_date:
            q += f" AND {sh_date} >= ?"
            params.append(str(start_date).strip()[:10])
        if end_date:
            q += f" AND {sh_date} <= ?"
            params.append(str(end_date).strip()[:10])
        return q, params

    def count_trades(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str | None = None,
        mode: str | None = None,
        modes: list[str] | tuple[str, ...] | None = None,
        market: str | None = None,
        exchange: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> int:
        where, params = self._trades_filter_clause(
            symbol=symbol,
            mode=mode,
            modes=modes,
            market=market,
            exchange=exchange,
            start_date=start_date,
            end_date=end_date,
        )
        row = conn.execute(
            f"SELECT COUNT(*) AS n FROM trade_records WHERE {where}", params
        ).fetchone()
        return int(row["n"]) if row else 0

    def get_trades(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str | None = None,
        mode: str | None = None,
        modes: list[str] | tuple[str, ...] | None = None,
        market: str | None = None,
        exchange: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        where, params = self._trades_filter_clause(
            symbol=symbol,
            mode=mode,
            modes=modes,
            market=market,
            exchange=exchange,
            start_date=start_date,
            end_date=end_date,
        )
        q = (
            f"SELECT * FROM trade_records WHERE {where} "
            "ORDER BY id DESC LIMIT ? OFFSET ?"
        )
        params.extend([limit, offset])
        return conn.execute(q, params).fetchall()

    def get_balance_curve(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str | None = None,
        limit: int = 500,
        exchange: str | None = None,
    ) -> list[sqlite3.Row]:
        where: list[str] = []
        params: list[Any] = []
        if run_id:
            where.append("run_id=?")
            params.append(run_id)
        if exchange and exchange not in ("all", ""):
            where.append("LOWER(COALESCE(exchange, 'binance'))=?")
            params.append(exchange.lower())
        sql = "SELECT timestamp, balance_usdt, event, exchange FROM account_snapshots"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return list(reversed(rows))

    def has_daily_report(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        *,
        exchange: str = "binance",
    ) -> bool:
        row = conn.execute(
            "SELECT 1 FROM daily_pnl_reports WHERE report_date=? AND exchange=? LIMIT 1",
            (report_date, (exchange or "binance").lower()),
        ).fetchone()
        return row is not None

    def save_daily_report(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        summary: dict[str, Any],
        items: list[dict[str, Any]],
        *,
        run_id: str = "live",
        exchange: str = "binance",
    ) -> None:
        generated_at = datetime.utcnow().isoformat()
        ex = (exchange or "binance").lower()
        conn.execute(
            "DELETE FROM daily_pnl_items WHERE report_date=? AND exchange=?",
            (report_date, ex),
        )
        conn.execute(
            "DELETE FROM daily_pnl_reports WHERE report_date=? AND exchange=?",
            (report_date, ex),
        )
        conn.execute(
            """INSERT INTO daily_pnl_reports
               (report_date, exchange, total_pnl_usdt, closed_count, win_count, loss_count,
                avg_pnl_pct, avg_hold_hours, generated_at, run_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                report_date,
                ex,
                summary["total_pnl_usdt"],
                summary["closed_count"],
                summary["win_count"],
                summary["loss_count"],
                summary.get("avg_pnl_pct"),
                summary.get("avg_hold_hours"),
                generated_at,
                run_id,
            ),
        )
        for item in items:
            conn.execute(
                """INSERT INTO daily_pnl_items
                   (report_date, exchange, position_id, symbol, buy_trade_id, sell_trade_id,
                    buy_price, sell_price, buy_amount_usdt, sell_amount_usdt,
                    buy_time, sell_time, buy_alert_type, sell_alert_type,
                    buy_alert_level, sell_alert_level, buy_alert_no, sell_alert_no,
                    buy_order_no, sell_order_no, pnl_usdt, pnl_pct, hold_hours,
                    fee_usdt, peak_price)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    report_date,
                    ex,
                    item.get("position_id"),
                    item["symbol"],
                    item.get("buy_trade_id"),
                    item.get("sell_trade_id"),
                    item.get("buy_price"),
                    item.get("sell_price"),
                    item.get("buy_amount_usdt"),
                    item.get("sell_amount_usdt"),
                    item.get("buy_time"),
                    item.get("sell_time"),
                    item.get("buy_alert_type"),
                    item.get("sell_alert_type"),
                    item.get("buy_alert_level"),
                    item.get("sell_alert_level"),
                    item.get("buy_alert_no"),
                    item.get("sell_alert_no"),
                    item.get("buy_order_no"),
                    item.get("sell_order_no"),
                    item.get("pnl_usdt"),
                    item.get("pnl_pct"),
                    item.get("hold_hours"),
                    item.get("fee_usdt"),
                    item.get("peak_price"),
                ),
            )

    def get_daily_report_summary(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        *,
        exchange: str = "binance",
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM daily_pnl_reports WHERE report_date=? AND exchange=?",
            (report_date, (exchange or "binance").lower()),
        ).fetchone()

    def count_daily_report_items(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        *,
        exchange: str = "binance",
    ) -> int:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM daily_pnl_items WHERE report_date=? AND exchange=?",
            (report_date, (exchange or "binance").lower()),
        ).fetchone()
        return int(row["n"]) if row else 0

    def get_daily_report_items(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        *,
        limit: int = 10,
        offset: int = 0,
        exchange: str = "binance",
    ) -> list[sqlite3.Row]:
        return conn.execute(
            """SELECT * FROM daily_pnl_items
               WHERE report_date=? AND exchange=?
               ORDER BY sell_time ASC, id ASC
               LIMIT ? OFFSET ?""",
            (report_date, (exchange or "binance").lower(), limit, offset),
        ).fetchall()

    def get_daily_report_pie(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        *,
        exchange: str = "binance",
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """SELECT symbol, SUM(pnl_usdt) AS pnl_usdt
               FROM daily_pnl_items
               WHERE report_date=? AND exchange=?
               GROUP BY symbol
               ORDER BY ABS(SUM(pnl_usdt)) DESC""",
            (report_date, (exchange or "binance").lower()),
        ).fetchall()
        return [
            {
                "symbol": r["symbol"],
                "pnl_usdt": round(float(r["pnl_usdt"]), 2),
                "abs_pnl_usdt": round(abs(float(r["pnl_usdt"])), 2),
            }
            for r in rows
        ]

    def list_daily_report_dates(
        self,
        conn: sqlite3.Connection,
        *,
        limit: int = 30,
        offset: int = 0,
        exchange: str | None = None,
    ) -> list[sqlite3.Row]:
        if exchange and exchange not in ("all", ""):
            return conn.execute(
                """SELECT * FROM daily_pnl_reports
                   WHERE exchange=?
                   ORDER BY report_date DESC
                   LIMIT ? OFFSET ?""",
                (exchange.lower(), limit, offset),
            ).fetchall()
        return conn.execute(
            """SELECT report_date,
                      SUM(total_pnl_usdt) AS total_pnl_usdt,
                      SUM(closed_count) AS closed_count,
                      SUM(win_count) AS win_count,
                      SUM(loss_count) AS loss_count,
                      MAX(generated_at) AS generated_at
               FROM daily_pnl_reports
               GROUP BY report_date
               ORDER BY report_date DESC
               LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()

    def count_daily_reports(
        self,
        conn: sqlite3.Connection,
        *,
        exchange: str | None = None,
    ) -> int:
        if exchange and exchange not in ("all", ""):
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM daily_pnl_reports WHERE exchange=?",
                (exchange.lower(),),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(DISTINCT report_date) AS n FROM daily_pnl_reports"
            ).fetchone()
        return int(row["n"]) if row else 0

    def insert_chart_label(
        self,
        conn: sqlite3.Connection,
        label: dict[str, Any],
    ) -> int:
        now = datetime.utcnow().isoformat()
        cur = conn.execute(
            """INSERT INTO chart_labels
               (symbol, market, exchange, interval, bar_time, price,
                side, quality, note, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(label["symbol"]).upper(),
                label.get("market") or "usdt_m",
                str(label.get("exchange") or "binance").lower(),
                str(label["interval"]),
                int(label["bar_time"]),
                float(label["price"]),
                str(label["side"]).upper(),
                str(label["quality"]).lower(),
                label.get("note"),
                now,
                now,
            ),
        )
        return int(cur.lastrowid)

    def update_chart_label(
        self,
        conn: sqlite3.Connection,
        label_id: int,
        updates: dict[str, Any],
    ) -> bool:
        allowed = {"side", "quality", "note", "price", "bar_time", "interval"}
        fields: list[str] = []
        params: list[Any] = []
        for key, value in updates.items():
            if key not in allowed:
                continue
            if key == "side" and value is not None:
                value = str(value).upper()
            if key == "quality" and value is not None:
                value = str(value).lower()
            fields.append(f"{key}=?")
            params.append(value)
        if not fields:
            return False
        fields.append("updated_at=?")
        params.append(datetime.utcnow().isoformat())
        params.append(int(label_id))
        cur = conn.execute(
            f"UPDATE chart_labels SET {', '.join(fields)} WHERE id=?",
            params,
        )
        return cur.rowcount > 0

    def delete_chart_label(self, conn: sqlite3.Connection, label_id: int) -> bool:
        cur = conn.execute("DELETE FROM chart_labels WHERE id=?", (int(label_id),))
        return cur.rowcount > 0

    def get_chart_label(
        self, conn: sqlite3.Connection, label_id: int
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM chart_labels WHERE id=?", (int(label_id),)
        ).fetchone()

    def list_chart_labels(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str | None = None,
        exchange: str | None = None,
        side: str | None = None,
        quality: str | None = None,
        interval: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        q = "SELECT * FROM chart_labels WHERE 1=1"
        params: list[Any] = []
        if symbol:
            q += " AND symbol=?"
            params.append(symbol.upper())
        if exchange and exchange not in ("all", ""):
            q += " AND exchange=?"
            params.append(exchange.lower())
        if side:
            q += " AND side=?"
            params.append(side.upper())
        if quality:
            q += " AND quality=?"
            params.append(quality.lower())
        if interval:
            q += " AND interval=?"
            params.append(interval)
        q += " ORDER BY bar_time DESC, id DESC LIMIT ? OFFSET ?"
        params.extend([int(limit), int(offset)])
        return list(conn.execute(q, params).fetchall())

    def count_chart_labels(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str | None = None,
        exchange: str | None = None,
        side: str | None = None,
        quality: str | None = None,
        interval: str | None = None,
    ) -> int:
        q = "SELECT COUNT(*) AS n FROM chart_labels WHERE 1=1"
        params: list[Any] = []
        if symbol:
            q += " AND symbol=?"
            params.append(symbol.upper())
        if exchange and exchange not in ("all", ""):
            q += " AND exchange=?"
            params.append(exchange.lower())
        if side:
            q += " AND side=?"
            params.append(side.upper())
        if quality:
            q += " AND quality=?"
            params.append(quality.lower())
        if interval:
            q += " AND interval=?"
            params.append(interval)
        row = conn.execute(q, params).fetchone()
        return int(row["n"]) if row else 0
