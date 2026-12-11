#!/usr/bin/env python3
"""Diagnose Upbit listing → futures signal status on VPS."""

from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

import yaml


def main() -> None:
    cfg = yaml.safe_load(Path("config.yaml").read_text())
    u = cfg.get("upbit") or {}
    x = u.get("x") or {}
    cat = ((cfg.get("scoring") or {}).get("catalyst") or {})
    print("=== config upbit ===")
    print(
        {
            k: u.get(k)
            for k in (
                "enabled",
                "open_futures",
                "telegram_alert",
                "require_krw_market",
                "poll_interval_seconds",
                "proxy",
            )
        }
    )
    print(
        "x:",
        {k: x.get(k) for k in ("enabled", "poll_interval_seconds", "telegram_channel")},
    )
    print("s_grade_triggers", cat.get("s_grade_triggers"))
    print("new_listing_bonus", cat.get("new_listing_bonus"))

    db = Path("data/trades.db")
    print("=== alert_log UPBIT_LISTING ===")
    if not db.is_file():
        print("missing", db)
        return
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    n = conn.execute(
        "SELECT COUNT(*) AS n FROM alert_log WHERE alert_type='UPBIT_LISTING'"
    ).fetchone()["n"]
    print("total_upbit_alerts", n)
    rows = conn.execute(
        """
        SELECT id, symbol, alert_level, exchange, signal_time,
               substr(COALESCE(message,''),1,100) AS msg
        FROM alert_log WHERE alert_type='UPBIT_LISTING'
        ORDER BY id DESC LIMIT 8
        """
    ).fetchall()
    for r in rows:
        print(dict(r))
    linked = conn.execute(
        """
        SELECT COUNT(*) AS n FROM trade_records tr
        JOIN alert_log a ON a.trade_order_no = tr.order_no
        WHERE a.alert_type='UPBIT_LISTING'
        """
    ).fetchone()["n"]
    print("linked_trades", linked)
    for r in conn.execute(
        """
        SELECT tr.order_no, tr.symbol, tr.side, tr.mode, tr.signal_time, tr.exchange
        FROM trade_records tr
        JOIN alert_log a ON a.trade_order_no = tr.order_no
        WHERE a.alert_type='UPBIT_LISTING'
        ORDER BY tr.id DESC LIMIT 5
        """
    ):
        print("trade", dict(r))

    # strategy_events mentioning UPBIT
    try:
        ev_n = conn.execute(
            """
            SELECT COUNT(*) AS n FROM strategy_events
            WHERE UPPER(COALESCE(alert_type,''))='UPBIT_LISTING'
               OR reason LIKE '%Upbit%' OR reason LIKE '%UPBIT%'
            """
        ).fetchone()["n"]
        print("strategy_events_upbitish", ev_n)
        for r in conn.execute(
            """
            SELECT id, event_type, symbol, side, alert_type, substr(reason,1,80) reason, event_time
            FROM strategy_events
            WHERE UPPER(COALESCE(alert_type,''))='UPBIT_LISTING'
               OR reason LIKE '%Upbit%' OR reason LIKE '%UPBIT%'
            ORDER BY id DESC LIMIT 5
            """
        ):
            print("event", dict(r))
    except sqlite3.OperationalError as exc:
        print("strategy_events skip:", exc)

    print("=== seen files ===")
    for p in (
        Path("data/seen_upbit_announcements.json"),
        Path("data/seen_upbit_x_posts.json"),
    ):
        if p.is_file():
            print(p, "bytes", p.stat().st_size, "mtime", p.stat().st_mtime)
            print(p.read_text()[-300:])
        else:
            print(p, "missing")


if __name__ == "__main__":
    main()
