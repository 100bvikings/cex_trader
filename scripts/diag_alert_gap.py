#!/usr/bin/env python3
"""Diagnose why overview/alerts last pump alert may be days old."""

from __future__ import annotations

import json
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
           FROM alert_log ORDER BY id DESC LIMIT 8"""
    ).fetchall()
    print("=== recent 8 alerts by id ===")
    for r in last:
        print(
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "type": r["alert_type"],
                "level": r["alert_level"],
                "score": r["score"],
                "signal_time": r["signal_time"],
                "sh": shanghai_date(r["signal_time"]),
            }
        )

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    print("tables", sorted(tables))
    if "runtime_state" in tables:
        rows = conn.execute(
            "SELECT key, updated_at, substr(value_json,1,240) AS v FROM runtime_state ORDER BY updated_at DESC"
        ).fetchall()
        print(f"=== runtime_state n={len(rows)} ===")
        for r in rows:
            print({"key": r["key"], "updated_at": r["updated_at"], "v": r["v"]})

    for fname in (
        "data/alert_cooldown.json",
        "/app/data/alert_cooldown.json",
        "data/config_overrides.yaml",
        "/app/data/config_overrides.yaml",
        "logs/debug/c_signals.log",
        "/app/logs/debug/c_signals.log",
    ):
        p = Path(fname)
        print(f"file {p} exists={p.is_file()} size={p.stat().st_size if p.is_file() else 0}")

    cpath = Path("/app/logs/debug/c_signals.log")
    if not cpath.is_file():
        cpath = Path("logs/debug/c_signals.log")
    if cpath.is_file():
        lines = cpath.read_text(errors="replace").splitlines()
        print(f"c_signals lines={len(lines)}")
        for line in lines[-8:]:
            print("C", line)

    # public Binance futures 24h gainers right now
    try:
        import urllib.request

        url = "https://fapi.binance.com/fapi/v1/ticker/24hr"
        with urllib.request.urlopen(url, timeout=15) as resp:
            tickers = json.loads(resp.read().decode())
        rows = []
        for t in tickers:
            sym = str(t.get("symbol") or "")
            if not sym.endswith("USDT") or "_" in sym:
                continue
            try:
                chg = float(t.get("priceChangePercent") or 0)
                vol = float(t.get("quoteVolume") or 0)
            except (TypeError, ValueError):
                continue
            if vol >= 5_000_000 and chg >= 5.0:
                rows.append((chg, vol, sym))
        rows.sort(reverse=True)
        print(f"=== binance futures gainers chg>=5 vol>=5M n={len(rows)} ===")
        for chg, vol, sym in rows[:15]:
            print(f"  {sym} +{chg:.2f}% vol={vol/1e6:.1f}M")
    except Exception as exc:
        print("gainer probe failed:", exc)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        raise
