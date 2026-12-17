#!/usr/bin/env python3
"""Host-side fallback: why BOTUSDT alerts on Shanghai 2026-12-17 did not open."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SH = ZoneInfo("Asia/Shanghai")


def main() -> None:
    db = Path(sys.argv[1] if len(sys.argv) > 1 else "data/trades.db")
    print("host_db", db, db.exists(), db.stat().st_size if db.exists() else 0)
    if not db.is_file():
        raise SystemExit(f"missing db {db}")
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    start = datetime(2026, 12, 17, 0, 0, tzinfo=SH).astimezone(timezone.utc).isoformat()
    end = datetime(2026, 12, 18, 0, 0, tzinfo=SH).astimezone(timezone.utc).isoformat()
    rows = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, price, signal_time, score_breakdown
           FROM alert_log
           WHERE symbol LIKE 'BOT%'
             AND signal_time >= ? AND signal_time < ?
           ORDER BY id""",
        (start, end),
    ).fetchall()
    print("BOT alerts Shanghai 2026-12-17", len(rows))
    for r in rows:
        detail = {}
        raw = r["score_breakdown"]
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {}
            if isinstance(parsed, dict):
                details = (
                    parsed.get("details")
                    if isinstance(parsed.get("details"), dict)
                    else parsed
                )
                detail = {
                    k: details.get(k)
                    for k in ("rsi", "change_1h_pct", "pump_score", "entry_quality_delta")
                }
                detail["momentum"] = parsed.get("momentum")
        print(
            {
                "id": r["id"],
                "level": r["alert_level"],
                "score": r["score"],
                "price": r["price"],
                "type": r["alert_type"],
                "signal_time": r["signal_time"],
                **detail,
            }
        )
    tables = {x[0] for x in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "trade_records" in tables:
        trades = conn.execute(
            """SELECT id, side, price, alert_type, score, signal_time, pnl_usdt
               FROM trade_records
               WHERE symbol LIKE 'BOT%'
                 AND signal_time >= ? AND signal_time < ?
               ORDER BY id""",
            (start, end),
        ).fetchall()
        print("bot_trades_dec17", len(trades))
        for t in trades:
            print(dict(t))
    if "strategy_events" in tables:
        ev = conn.execute(
            """SELECT event_time, event_type, side, score, price, reason
               FROM strategy_events
               WHERE symbol LIKE 'BOT%'
                 AND event_time >= ? AND event_time < ?
               ORDER BY id""",
            (start, end),
        ).fetchall()
        print("bot_events_dec17", len(ev))
        for e in ev:
            print(dict(e))
    if "positions" in tables:
        pos = conn.execute(
            """SELECT id, status, position_side, entry_price, entry_time, exit_time
               FROM positions
               WHERE symbol LIKE 'BOT%' AND entry_time >= ?
               ORDER BY id DESC LIMIT 8""",
            (start,),
        ).fetchall()
        print("bot_positions_since_dec17", [dict(p) for p in pos])


if __name__ == "__main__":
    main()
