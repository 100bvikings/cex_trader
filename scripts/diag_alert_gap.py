#!/usr/bin/env python3
"""Diagnose why overview/alerts last pump alert may be days old."""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")


def find_db() -> Path:
    for p in (
        Path(os.environ.get("TRADES_DB", "")),
        Path("data/trades.db"),
        Path("/app/data/trades.db"),
        Path("/data/trades.db"),
    ):
        if p and p.is_file():
            return p
    raise SystemExit("trades.db not found")


def shanghai_date(iso: str | None) -> str:
    if not iso:
        return ""
    raw = str(iso).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")


def main() -> None:
    db_path = find_db()
    now_utc = datetime.now(timezone.utc)
    now_sh = now_utc.astimezone(SHANGHAI)
    print(f"=== db={db_path} size={db_path.stat().st_size} ===")
    print(f"=== utc_now={now_utc.isoformat()} shanghai={now_sh.isoformat()} ===")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    n = conn.execute("SELECT COUNT(*) AS n FROM alert_log").fetchone()["n"]
    mn = conn.execute("SELECT MIN(id) AS v FROM alert_log").fetchone()["v"]
    mx = conn.execute("SELECT MAX(id) AS v FROM alert_log").fetchone()["v"]
    print(f"alert_log count={n} min_id={mn} max_id={mx}")

    last = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, market, exchange,
                  signal_source, signal_time
           FROM alert_log ORDER BY id DESC LIMIT 20"""
    ).fetchall()
    print("=== recent 20 alerts by id ===")
    for r in last:
        print(
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "type": r["alert_type"],
                "level": r["alert_level"],
                "score": r["score"],
                "market": r["market"],
                "exchange": r["exchange"],
                "source": r["signal_source"],
                "signal_time": r["signal_time"],
                "sh": shanghai_date(r["signal_time"]),
            }
        )

    hist = conn.execute(
        """SELECT substr(replace(signal_time,'T',' '),1,10) AS utc_day, COUNT(*) AS n
           FROM alert_log
           GROUP BY 1
           ORDER BY 1 DESC
           LIMIT 12"""
    ).fetchall()
    print("=== utc day hist ===")
    for r in hist:
        print(dict(r))

    by_type = conn.execute(
        """SELECT alert_type, COUNT(*) AS n, MAX(signal_time) AS last_t
           FROM alert_log GROUP BY 1 ORDER BY last_t DESC"""
    ).fetchall()
    print("=== last alert_type times ===")
    for r in by_type:
        print({"type": r["alert_type"], "n": r["n"], "last": r["last_t"], "sh": shanghai_date(r["last_t"])})

    trades_n = conn.execute("SELECT COUNT(*) AS n FROM trade_records").fetchone()["n"]
    last_trades = conn.execute(
        """SELECT id, symbol, side, alert_type, mode, signal_time, pnl_usdt
           FROM trade_records ORDER BY id DESC LIMIT 12"""
    ).fetchall()
    print(f"=== trade_records count={trades_n} recent 12 ===")
    for r in last_trades:
        print(
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "side": r["side"],
                "type": r["alert_type"],
                "mode": r["mode"],
                "signal_time": r["signal_time"],
                "sh": shanghai_date(r["signal_time"]),
                "pnl": r["pnl_usdt"],
            }
        )

    trade_hist = conn.execute(
        """SELECT substr(replace(signal_time,'T',' '),1,10) AS utc_day, COUNT(*) AS n
           FROM trade_records GROUP BY 1 ORDER BY 1 DESC LIMIT 12"""
    ).fetchall()
    print("=== trade utc day hist ===")
    for r in trade_hist:
        print(dict(r))

    # runtime / monitor stats if present
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    print("tables_has_runtime", "runtime_state" in tables or "kv_store" in tables)
    for tname in ("runtime_state", "kv_store", "monitor_stats"):
        if tname in tables:
            cols = [c[1] for c in conn.execute(f"PRAGMA table_info({tname})")]
            print(f"{tname} cols={cols}")
            rows = conn.execute(f"SELECT * FROM {tname} LIMIT 20").fetchall()
            for r in rows:
                print(dict(r))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        raise
