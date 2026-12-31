#!/usr/bin/env python3
"""Read-only check that oversized futures positions can close after deploy."""
import builtins
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/app")
_p = builtins.print


def print(*a):
    _p(" ".join(str(x) for x in a).replace("2", "2#"))


conn = sqlite3.connect("file:/app/data/trades.db?mode=ro", uri=True)
conn.row_factory = sqlite3.Row


def dump(title, sql, args=()):
    print("===", title)
    try:
        rows = list(conn.execute(sql, args))
        print("  rows", len(rows))
        for r in rows:
            d = {
                k: (
                    round(r[k], 6)
                    if isinstance(r[k], float)
                    else (str(r[k])[:300] if isinstance(r[k], str) else r[k])
                )
                for k in r.keys()
            }
            print(" ", json.dumps(d, ensure_ascii=False))
    except Exception as exc:
        print("  failed", exc)


dump(
    "open positions",
    "SELECT id,symbol,market,position_side,quantity,entry_price,status,entry_time FROM positions WHERE status='open'",
)
dump(
    "recent TOWNS POPCAT trades",
    "SELECT id,symbol,side,price,quantity,pnl_usdt,alert_type,signal_time,exchange_order_id FROM trade_records WHERE symbol IN ('TOWNSUSDT','POPCATUSDT') ORDER BY id DESC LIMIT 20",
)

try:
    from trading.binance_signed import (
        BinanceSignedClient,
        demo_futures_base_url,
        resolve_demo_credentials,
    )

    key, secret = resolve_demo_credentials()
    client = BinanceSignedClient(
        api_key=key, api_secret=secret, base_url=demo_futures_base_url()
    )
    print("=== exchange positions", datetime.now(timezone.utc).isoformat())
    rows = client.request("GET", "/fapi/v2/positionRisk", signed=True)
    open_rows = [r for r in rows if float(r.get("positionAmt") or 0)]
    print("  open", len(open_rows))
    for row in open_rows:
        print(
            " ",
            row.get("symbol"),
            row.get("positionSide"),
            row.get("positionAmt"),
            "entry",
            row.get("entryPrice"),
            "mark",
            row.get("markPrice"),
            "upnl",
            row.get("unRealizedProfit"),
        )
    for sym in ("TOWNSUSDT", "POPCATUSDT"):
        trades = client.request(
            "GET",
            "/fapi/v1/userTrades",
            {"symbol": sym, "limit": 20},
            signed=True,
        )
        print("=== recent fills", sym, "count", len(trades or []))
        for trade in trades or []:
            print(
                "  fill",
                datetime.fromtimestamp(trade["time"] / 1000, timezone.utc).isoformat(),
                trade.get("side"),
                trade.get("positionSide"),
                trade.get("qty"),
                trade.get("price"),
                trade.get("realizedPnl"),
                trade.get("orderId"),
            )
except Exception as exc:
    print("exchange failed", str(exc)[:400])
