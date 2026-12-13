#!/usr/bin/env python3
"""交易记录查询默认应包含 binance_demo，不能只查 paper。"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database


def main() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE trade_records (
          id INTEGER PRIMARY KEY,
          mode TEXT, symbol TEXT, market TEXT, side TEXT,
          price REAL, quantity REAL, cost_usdt REAL, fee_usdt REAL,
          alert_type TEXT, alert_level TEXT, score REAL,
          score_breakdown TEXT, signal_time TEXT, position_id INTEGER,
          pnl_usdt REAL, pnl_pct REAL, run_id TEXT, order_no TEXT,
          exchange_order_id TEXT, client_order_id TEXT,
          exchange TEXT DEFAULT 'binance'
        );
        INSERT INTO trade_records (id, mode, symbol, market, side, price, quantity, cost_usdt, signal_time, exchange)
        VALUES
          (1, 'paper', 'AAAUSDT', 'spot', 'sell', 1, 1, 1, '2026-01-01T00:00:00+00:00', 'binance'),
          (2, 'binance_demo', 'BBBUSDT', 'spot', 'sell', 1, 1, 1, '2026-01-02T00:00:00+00:00', 'binance'),
          (3, 'live_futures', 'CCCUSDT', 'usdt_m', 'close_long', 1, 1, 1, '2026-01-03T00:00:00+00:00', 'binance'),
          (4, 'venue', 'DDDUSDT', 'spot', 'buy', 1, 1, 1, '2026-01-04T00:00:00+00:00', 'bitget'),
          (5, 'live_futures', 'OGUSDT', 'usdt_m', 'open_long', 1, 1, 1, '2026-12-12T16:30:00+00:00', 'binance');
        """
    )
    db = Database.__new__(Database)
    # default: include demo + OKX/Bitget venue fills
    rows = db.get_trades(conn, limit=10)
    modes = {r["mode"] for r in rows}
    assert "binance_demo" in modes, modes
    assert "paper" in modes, modes
    assert "venue" in modes, modes
    assert db.count_trades(conn) == 5
    assert db.count_trades(conn, exchange="bitget") == 1
    assert [r["symbol"] for r in db.get_trades(conn, exchange="bitget")] == ["DDDUSDT"]
    # explicit paper-only still works
    assert db.count_trades(conn, mode="paper") == 1
    assert [r["symbol"] for r in db.get_trades(conn, mode="paper")] == ["AAAUSDT"]
    # symbol + Shanghai date range (UTC 16:30 → SH 2026-12-13)
    assert db.count_trades(conn, symbol="OG") == 1
    assert db.count_trades(conn, symbol="ogusdt", start_date="2026-12-13", end_date="2026-12-13") == 1
    assert db.count_trades(conn, start_date="2026-12-13", end_date="2026-12-13") == 1
    assert db.count_trades(conn, start_date="2026-12-12", end_date="2026-12-12") == 0
    assert [r["symbol"] for r in db.get_trades(conn, symbol="CCC", market="usdt_m")] == ["CCCUSDT"]
    print("test_trades_mode_filter: OK")


if __name__ == "__main__":
    main()
