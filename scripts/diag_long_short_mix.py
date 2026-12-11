#!/usr/bin/env python3
"""VPS: 合约多空开平仓占比一览。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

candidates = [
    Path("/app/data/trades.db"),
    Path("/app/data/trading.db"),
    Path("data/trades.db"),
    Path("data/trading.db"),
]
db = next((p for p in candidates if p.exists()), None)
if not db:
    raise SystemExit(f"NO_DB {candidates}")
print("=== db", db)
conn = sqlite3.connect(str(db))
conn.row_factory = sqlite3.Row

print("\n=== trade_records usdt_m by side")
for r in conn.execute(
    """
    SELECT side, COUNT(*) n,
           SUM(CASE WHEN pnl_usdt IS NOT NULL THEN 1 ELSE 0 END) with_pnl,
           ROUND(SUM(COALESCE(pnl_usdt,0)),2) net_pnl
    FROM trade_records
    WHERE market='usdt_m'
    GROUP BY side ORDER BY n DESC
    """
):
    print(dict(r))

print("\n=== positions usdt_m by position_side / status")
for r in conn.execute(
    """
    SELECT COALESCE(position_side,'?') side, status, COUNT(*) n
    FROM positions
    WHERE market='usdt_m'
    GROUP BY position_side, status
    ORDER BY n DESC
    """
):
    print(dict(r))

print("\n=== open_triggers from recent closes alert_type (short-ish)")
for r in conn.execute(
    """
    SELECT alert_type, side, COUNT(*) n
    FROM trade_records
    WHERE market='usdt_m'
      AND (side LIKE '%short%' OR UPPER(COALESCE(alert_type,'')) LIKE '%SHORT%')
    GROUP BY alert_type, side
    ORDER BY n DESC
    LIMIT 30
    """
):
    print(dict(r))

print("\n=== sample SHORT closes if any")
for r in conn.execute(
    """
    SELECT id, signal_time, symbol, side, alert_type, pnl_usdt, position_id
    FROM trade_records
    WHERE market='usdt_m' AND side='close_short'
    ORDER BY id DESC LIMIT 10
    """
):
    print(dict(r))

print("\n=== sample open_short if any")
for r in conn.execute(
    """
    SELECT id, signal_time, symbol, side, alert_type, score, position_id, mode
    FROM trade_records
    WHERE market='usdt_m' AND side='open_short'
    ORDER BY id DESC LIMIT 10
    """
):
    print(dict(r))

print("\n=== strategy_events short-related")
try:
    for r in conn.execute(
        """
        SELECT event_type, side, COUNT(*) n
        FROM strategy_events
        WHERE UPPER(COALESCE(side,''))='SHORT'
           OR UPPER(COALESCE(event_type,'')) LIKE '%SHORT%'
        GROUP BY event_type, side
        """
    ):
        print(dict(r))
except Exception as exc:
    print("no strategy_events yet:", exc)

print("\n=== done")
