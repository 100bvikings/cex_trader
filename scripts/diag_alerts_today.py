#!/usr/bin/env python3
"""Diagnose overview alerts_today vs alert_log totals on VPS DB."""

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


def shanghai_today() -> str:
    return datetime.now(SHANGHAI).strftime("%Y-%m-%d")


def sqlite_shanghai_date(column: str) -> str:
    normalized = f"substr(replace({column}, 'T', ' '), 1, 19)"
    return f"date(datetime({normalized}, '+8 hours'))"


def main() -> None:
    db_path = find_db()
    print(f"=== db={db_path} ===")
    print(f"=== utc_now={datetime.now(timezone.utc).isoformat()} shanghai_today={shanghai_today()} ===")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    today = shanghai_today()
    date_expr = sqlite_shanghai_date("signal_time")

    total = conn.execute("SELECT COUNT(*) AS n FROM alert_log").fetchone()["n"]
    print(f"alert_log total={total}")

    by_ex = conn.execute(
        "SELECT LOWER(COALESCE(exchange,'')) AS ex, COUNT(*) AS n FROM alert_log GROUP BY 1 ORDER BY n DESC"
    ).fetchall()
    print("by_exchange:", [dict(r) for r in by_ex])

    by_mkt = conn.execute(
        "SELECT LOWER(COALESCE(market,'')) AS m, COUNT(*) AS n FROM alert_log GROUP BY 1 ORDER BY n DESC"
    ).fetchall()
    print("by_market:", [dict(r) for r in by_mkt])

    non_spot = conn.execute(
        """SELECT COUNT(*) AS n FROM alert_log
           WHERE LOWER(COALESCE(market,''))!='spot'
             AND UPPER(COALESCE(alert_type,''))!='PUMP_SPOT'"""
    ).fetchone()["n"]
    print(f"non_spot={non_spot}")

    alerts_today_all = conn.execute(
        f"SELECT COUNT(*) AS n FROM alert_log WHERE {date_expr} = ?",
        (today,),
    ).fetchone()["n"]
    alerts_today_binance = conn.execute(
        f"""SELECT COUNT(*) AS n FROM alert_log
            WHERE {date_expr} = ?
              AND LOWER(COALESCE(exchange, 'binance')) = 'binance'""",
        (today,),
    ).fetchone()["n"]
    print(f"alerts_today_all={alerts_today_all} alerts_today_binance={alerts_today_binance}")

    # Sample recent signal_time shapes + derived shanghai dates
    rows = conn.execute(
        f"""SELECT id, symbol, alert_level, alert_type, market, exchange, signal_time,
                   {date_expr} AS sh_date
            FROM alert_log ORDER BY id DESC LIMIT 15"""
    ).fetchall()
    print("=== recent 15 ===")
    for r in rows:
        print(
            dict(
                id=r["id"],
                symbol=r["symbol"],
                level=r["alert_level"],
                type=r["alert_type"],
                market=r["market"],
                exchange=r["exchange"],
                signal_time=r["signal_time"],
                sh_date=r["sh_date"],
            )
        )

    # Day histogram last 7 shanghai dates
    hist = conn.execute(
        f"""SELECT {date_expr} AS d, COUNT(*) AS n
            FROM alert_log
            GROUP BY 1
            ORDER BY 1 DESC
            LIMIT 10"""
    ).fetchall()
    print("=== day hist (top 10) ===")
    for r in hist:
        print(dict(r))

    # Empty exchange string vs NULL
    empty_ex = conn.execute(
        "SELECT COUNT(*) AS n FROM alert_log WHERE exchange IS NULL OR TRIM(exchange)=''"
    ).fetchone()["n"]
    print(f"empty_or_null_exchange={empty_ex}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        raise
