#!/usr/bin/env python3
"""VPS 诊断：今天 Upbit 上线 DIA/GEN/DNA 是否被监控到。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

DBS = [Path("/app/data/trades.db"), Path("data/trades.db")]
SEEN = [
    Path("/app/data/seen_upbit_announcements.json"),
    Path("data/seen_upbit_announcements.json"),
    Path("/app/data/seen_upbit_x_posts.json"),
    Path("data/seen_upbit_x_posts.json"),
]


def main() -> None:
    db_path = next((p for p in DBS if p.exists()), None)
    print("=== db", db_path)
    if db_path:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT id, symbol, alert_type, alert_level, signal_time, message, signal_source, trade_order_no
               FROM alert_log
               WHERE alert_type='UPBIT_LISTING'
                  OR (signal_time >= '2026-12-23' AND (symbol LIKE 'DIA%' OR symbol LIKE 'GEN%' OR symbol LIKE 'DNA%'))
               ORDER BY id DESC LIMIT 40"""
        ).fetchall()
        recent_upbit = conn.execute(
            """SELECT id, symbol, alert_type, signal_time, message
               FROM alert_log
               WHERE alert_type='UPBIT_LISTING'
               ORDER BY id DESC LIMIT 8"""
        ).fetchall()
        print("=== recent UPBIT_LISTING", len(recent_upbit))
        for r in recent_upbit:
            print(f"  #{r['id']} {r['signal_time']} {r['symbol']} {(r['message'] or '')[:100]}")
        print("=== alerts", len(rows))
        for r in rows:
            print(
                f"  #{r['id']} {r['signal_time']} {r['symbol']} {r['alert_type']} "
                f"src={r['signal_source']} trade={r['trade_order_no']} {(r['message'] or '')[:80]}"
            )
        trades = conn.execute(
            """SELECT id, symbol, side, alert_type, signal_time, order_no, price
               FROM trade_records
               WHERE symbol IN ('DIAUSDT','GENUSDT','DNAUSDT')
               ORDER BY id DESC LIMIT 20"""
        ).fetchall()
        print("=== trades", len(trades))
        for r in trades:
            print(
                f"  #{r['id']} {r['signal_time']} {r['symbol']} {r['side']} "
                f"{r['alert_type']} {r['order_no']} px={r['price']}"
            )
        pos = conn.execute(
            """SELECT id, symbol, status, position_side, entry_time, quantity
               FROM positions
               WHERE symbol IN ('DIAUSDT','GENUSDT','DNAUSDT')
               ORDER BY id DESC LIMIT 20"""
        ).fetchall()
        print("=== positions", len(pos))
        for r in pos:
            print(
                f"  #{r['id']} {r['symbol']} {r['status']} {r['position_side']} "
                f"qty={r['quantity']} entry={r['entry_time']}"
            )
        try:
            rt = conn.execute(
                "SELECT value_json, updated_at FROM runtime_state WHERE key='signal_sources'"
            ).fetchone()
            print("=== signal_sources", rt["updated_at"] if rt else None)
            if rt:
                print(str(rt["value_json"])[:2000])
        except Exception as exc:
            print("signal_sources failed", exc)

    for path in SEEN:
        if not path.exists():
            continue
        print("=== seen", path)
        try:
            data = json.loads(path.read_text())
        except Exception as exc:
            print("  read failed", exc)
            continue
        if isinstance(data, list):
            ids = [str(x) for x in data]
            for key in ("tg:2378", "tg:2379", "tg:2380", "tg:2381", "tg:2382"):
                print(f"  has {key}: {key in ids}")
            print("  count", len(data), "tail", data[-8:])
        else:
            print("  ", str(data)[:400])


if __name__ == "__main__":
    main()
