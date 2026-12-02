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
    wallet TEXT NOT NULL DEFAULT 'spot'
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
    open_fee_usdt REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS wallet_transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_wallet TEXT NOT NULL,
    to_wallet TEXT NOT NULL,
    amount_usdt REAL NOT NULL,
    timestamp TEXT NOT NULL,
    run_id TEXT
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
    venues_seen TEXT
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
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_snapshots (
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

CREATE TABLE IF NOT EXISTS daily_pnl_reports (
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

CREATE TABLE IF NOT EXISTS daily_pnl_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL,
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
    peak_price REAL,
    FOREIGN KEY (report_date) REFERENCES daily_pnl_reports(report_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_pnl_items_date ON daily_pnl_items(report_date);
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
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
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
                run_id TEXT
            )"""
        )
        self._backfill_order_numbers(conn)
        self._backfill_alert_numbers(conn)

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
    ) -> None:
        conn.execute(
            """INSERT INTO account_snapshots
               (timestamp, balance_usdt, event, trade_id, run_id, delta_usdt, wallet)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                timestamp.isoformat(),
                balance_usdt,
                event,
                trade_id,
                run_id,
                delta_usdt,
                wallet or "spot",
            ),
        )

    def insert_transfer(self, conn: sqlite3.Connection, record: dict[str, Any]) -> int:
        cur = conn.execute(
            """INSERT INTO wallet_transfers
               (from_wallet, to_wallet, amount_usdt, timestamp, run_id)
               VALUES (?, ?, ?, ?, ?)""",
            (
                record["from_wallet"],
                record["to_wallet"],
                record["amount_usdt"],
                record["timestamp"],
                record.get("run_id"),
            ),
        )
        return int(cur.lastrowid)

    def get_transfers(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str = "live",
        limit: int = 50,
    ) -> list[sqlite3.Row]:
        return conn.execute(
            """SELECT * FROM wallet_transfers
               WHERE run_id=? ORDER BY id DESC LIMIT ?""",
            (run_id, limit),
        ).fetchall()

    def sum_cash_adjustments(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str = "live",
        since: str | None = None,
        wallet: str = "spot",
    ) -> float:
        sql = """SELECT COALESCE(SUM(delta_usdt), 0) AS total
                 FROM account_snapshots
                 WHERE run_id=? AND event IN ('deposit', 'withdraw')
                   AND COALESCE(wallet, 'spot')=?"""
        params: list[Any] = [run_id, wallet or "spot"]
        if since:
            sql += " AND timestamp >= ?"
            params.append(since)
        row = conn.execute(sql, params).fetchone()
        return float(row["total"] or 0)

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
        ):
            counts[table] = _count(table)
            conn.execute(f"DELETE FROM {table}")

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
        cur = conn.execute(
            """INSERT INTO alert_log
               (symbol, market, alert_type, alert_level, score, price,
                signal_time, message, score_breakdown, run_id, trade_order_no, alert_no,
                exchange, venues_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM positions WHERE status='open'"
        params: list[Any] = []
        if run_id:
            sql += " AND run_id=?"
            params.append(run_id)
        if market:
            sql += " AND market=?"
            params.append(market)
        return conn.execute(sql, params).fetchall()

    def get_balance_from_snapshots(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        *,
        wallet: str = "spot",
    ) -> float | None:
        w = wallet or "spot"
        cur = conn.execute(
            """SELECT balance_usdt FROM account_snapshots
               WHERE run_id=? AND COALESCE(wallet, 'spot')=?
               ORDER BY id DESC LIMIT 1""",
            (run_id, w),
        )
        row = cur.fetchone()
        return float(row["balance_usdt"]) if row else None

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
    ) -> None:
        conn.execute(
            """INSERT INTO market_snapshots
               (symbol, market, price, change_1m_pct, change_5m_pct, change_1h_pct, change_24h_pct,
                quote_volume_24h, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(symbol, market) DO UPDATE SET
                 price=excluded.price,
                 change_1m_pct=excluded.change_1m_pct,
                 change_5m_pct=excluded.change_5m_pct,
                 change_1h_pct=excluded.change_1h_pct,
                 change_24h_pct=excluded.change_24h_pct,
                 quote_volume_24h=excluded.quote_volume_24h,
                 updated_at=excluded.updated_at""",
            (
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
               (symbol, market, price, change_1m_pct, change_5m_pct, change_1h_pct, change_24h_pct,
                quote_volume_24h, updated_at, market_cap_usdt)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(symbol, market) DO UPDATE SET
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
    ) -> list[str]:
        """按 24h 成交额取 Top N，用于 ATH/市值 enrich（避免全量几千次 REST）。"""
        cur = conn.execute(
            """SELECT symbol FROM market_snapshots
               WHERE market=?
               ORDER BY quote_volume_24h DESC
               LIMIT ?""",
            (market, limit),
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
    ) -> list[sqlite3.Row]:
        allowed = {"change_5m_pct", "change_1h_pct", "change_24h_pct", "change_1m_pct", "updated_at"}
        col = order_by if order_by in allowed else "change_24h_pct"
        where = ["market=?"]
        params: list[Any] = [market]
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
    ) -> int:
        if not symbols:
            return 0
        existing = self.list_market_snapshot_symbols(conn, market=market)
        stale = [sym for sym in existing if sym not in symbols]
        if not stale:
            return 0
        placeholders = ",".join("?" * len(stale))
        cur = conn.execute(
            f"DELETE FROM market_snapshots WHERE market=? AND symbol IN ({placeholders})",
            [market, *stale],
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
    ) -> int:
        extra, params = self._market_snapshot_filters(
            tab=tab,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
        )
        where = ["market=?"]
        qparams: list[Any] = [market]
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
    ) -> list[sqlite3.Row]:
        col, direction = self._market_snapshot_sort(order_by, order_dir)
        extra, params = self._market_snapshot_filters(
            tab=tab,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
        )
        where = ["market=?"]
        qparams: list[Any] = [market]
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
                WHERE market=?
                ORDER BY {col} {direction}, symbol ASC""",
            (market,),
        )
        return cur.fetchall()

    def list_market_snapshot_symbols(
        self, conn: sqlite3.Connection, *, market: str = "spot"
    ) -> list[str]:
        cur = conn.execute(
            "SELECT symbol FROM market_snapshots WHERE market=? ORDER BY symbol",
            (market,),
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
    ) -> None:
        conn.execute(
            """UPDATE market_snapshots
               SET market_cap_usdt=?, ath_price=?, atl_price=?, stats_updated_at=?
               WHERE symbol=? AND market=?""",
            (
                market_cap_usdt,
                ath_price,
                atl_price,
                stats_updated_at.isoformat(),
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

    def count_alerts(
        self,
        conn: sqlite3.Connection,
        *,
        level: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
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
        q += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        return conn.execute(q, params).fetchall()

    @staticmethod
    def _trade_mode_clause(
        *,
        mode: str | None = None,
        modes: list[str] | tuple[str, ...] | None = None,
    ) -> tuple[str, list[Any]]:
        """Dashboard 默认包含 paper + Demo/实盘；勿只查 paper（Demo 成交会整页空白）。"""
        if modes is not None:
            use = [str(m) for m in modes if m]
        elif mode:
            use = [str(mode)]
        else:
            use = ["paper", "binance_demo", "live", "live_futures"]
        if not use:
            use = ["paper", "binance_demo", "live", "live_futures"]
        placeholders = ",".join("?" for _ in use)
        return f"mode IN ({placeholders})", use

    def count_trades(
        self,
        conn: sqlite3.Connection,
        *,
        symbol: str | None = None,
        mode: str | None = None,
        modes: list[str] | tuple[str, ...] | None = None,
        market: str | None = None,
        exchange: str | None = None,
    ) -> int:
        mode_sql, mode_params = self._trade_mode_clause(mode=mode, modes=modes)
        q = f"SELECT COUNT(*) AS n FROM trade_records WHERE {mode_sql}"
        params: list[Any] = list(mode_params)
        if symbol:
            q += " AND symbol=?"
            params.append(symbol)
        if market:
            q += " AND market=?"
            params.append(market)
        if exchange and exchange not in ("all", ""):
            q += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        row = conn.execute(q, params).fetchone()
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
        limit: int = 100,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        mode_sql, mode_params = self._trade_mode_clause(mode=mode, modes=modes)
        q = f"SELECT * FROM trade_records WHERE {mode_sql}"
        params: list[Any] = list(mode_params)
        if symbol:
            q += " AND symbol=?"
            params.append(symbol)
        if market:
            q += " AND market=?"
            params.append(market)
        if exchange and exchange not in ("all", ""):
            q += " AND LOWER(COALESCE(exchange, 'binance'))=?"
            params.append(exchange.lower())
        q += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        return conn.execute(q, params).fetchall()

    def get_balance_curve(
        self,
        conn: sqlite3.Connection,
        *,
        run_id: str | None = None,
        limit: int = 500,
    ) -> list[sqlite3.Row]:
        if run_id:
            cur = conn.execute(
                """SELECT timestamp, balance_usdt, event FROM account_snapshots
                   WHERE run_id=? ORDER BY id DESC LIMIT ?""",
                (run_id, limit),
            )
        else:
            cur = conn.execute(
                """SELECT timestamp, balance_usdt, event FROM account_snapshots
                   ORDER BY id DESC LIMIT ?""",
                (limit,),
            )
        rows = cur.fetchall()
        return list(reversed(rows))

    def has_daily_report(self, conn: sqlite3.Connection, report_date: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM daily_pnl_reports WHERE report_date=? LIMIT 1",
            (report_date,),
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
    ) -> None:
        generated_at = datetime.utcnow().isoformat()
        conn.execute("DELETE FROM daily_pnl_items WHERE report_date=?", (report_date,))
        conn.execute("DELETE FROM daily_pnl_reports WHERE report_date=?", (report_date,))
        conn.execute(
            """INSERT INTO daily_pnl_reports
               (report_date, total_pnl_usdt, closed_count, win_count, loss_count,
                avg_pnl_pct, avg_hold_hours, generated_at, run_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                report_date,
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
                   (report_date, position_id, symbol, buy_trade_id, sell_trade_id,
                    buy_price, sell_price, buy_amount_usdt, sell_amount_usdt,
                    buy_time, sell_time, buy_alert_type, sell_alert_type,
                    buy_alert_level, sell_alert_level, buy_alert_no, sell_alert_no,
                    buy_order_no, sell_order_no, pnl_usdt, pnl_pct, hold_hours,
                    fee_usdt, peak_price)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    report_date,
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
        self, conn: sqlite3.Connection, report_date: str
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM daily_pnl_reports WHERE report_date=?",
            (report_date,),
        ).fetchone()

    def count_daily_report_items(self, conn: sqlite3.Connection, report_date: str) -> int:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM daily_pnl_items WHERE report_date=?",
            (report_date,),
        ).fetchone()
        return int(row["n"]) if row else 0

    def get_daily_report_items(
        self,
        conn: sqlite3.Connection,
        report_date: str,
        *,
        limit: int = 10,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        return conn.execute(
            """SELECT * FROM daily_pnl_items
               WHERE report_date=?
               ORDER BY sell_time ASC, id ASC
               LIMIT ? OFFSET ?""",
            (report_date, limit, offset),
        ).fetchall()

    def get_daily_report_pie(
        self, conn: sqlite3.Connection, report_date: str
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """SELECT symbol, SUM(pnl_usdt) AS pnl_usdt
               FROM daily_pnl_items
               WHERE report_date=?
               GROUP BY symbol
               ORDER BY ABS(SUM(pnl_usdt)) DESC""",
            (report_date,),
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
    ) -> list[sqlite3.Row]:
        return conn.execute(
            """SELECT * FROM daily_pnl_reports
               ORDER BY report_date DESC
               LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()

    def count_daily_reports(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT COUNT(*) AS n FROM daily_pnl_reports").fetchone()
        return int(row["n"]) if row else 0
