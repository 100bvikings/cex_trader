#!/usr/bin/env python3
"""Read-only check of why TOWNS stayed open and closes failed."""
import builtins
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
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
                    else (str(r[k])[:400] if isinstance(r[k], str) else r[k])
                )
                for k in r.keys()
            }
            print(" ", json.dumps(d, ensure_ascii=False))
    except Exception as exc:
        print("  failed", exc)


dump("open positions", "SELECT * FROM positions WHERE status='open'")
dump(
    "TOWNS position history",
    "SELECT id,symbol,status,quantity,entry_price,entry_time,exit_time,peak_price,trough_price,exchange_order_id FROM positions WHERE symbol='TOWNSUSDT' ORDER BY id",
)
dump(
    "TOWNS trades",
    "SELECT id,side,price,quantity,pnl_usdt,alert_type,signal_time,position_id FROM trade_records WHERE symbol='TOWNSUSDT' ORDER BY id",
)
dump(
    "TOWNS events",
    "SELECT id,event_time,event_type,alert_type,price,pnl_pct,substr(reason,1,180) reason FROM strategy_events WHERE symbol='TOWNSUSDT' ORDER BY id DESC LIMIT 20",
)
dump(
    "trade id range",
    "SELECT MIN(id) min_id, MAX(id) max_id, MIN(signal_time) first_ts, MAX(signal_time) last_ts, COUNT(*) n FROM trade_records",
)

try:
    from core.config_manager import ConfigManager
    from trading.binance_signed import (
        BinanceSignedClient,
        demo_futures_base_url,
        resolve_demo_credentials,
    )
    from trading.mode_util import trading_mode

    cfg = ConfigManager(Path("/app/config.yaml")).get_effective()
    print("=== mode", trading_mode(cfg), "now", datetime.now(timezone.utc).isoformat())
    key, secret = resolve_demo_credentials()
    client = BinanceSignedClient(
        api_key=key, api_secret=secret, base_url=demo_futures_base_url()
    )
    rows = client.request("GET", "/fapi/v2/positionRisk", signed=True)
    print("=== exchange positions")
    for row in rows:
        if float(row.get("positionAmt") or 0):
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

    start = datetime(2026, 12, 20, tzinfo=timezone.utc)
    end = datetime.now(timezone.utc)
    print("=== TOWNS fills since 2026-12-20")
    cursor = start
    fills = []
    while cursor < end:
        window_end = min(cursor + timedelta(days=6), end)
        batch = client.request(
            "GET",
            "/fapi/v1/userTrades",
            {
                "symbol": "TOWNSUSDT",
                "startTime": int(cursor.timestamp() * 1000),
                "endTime": int(window_end.timestamp() * 1000),
                "limit": 1000,
            },
            signed=True,
        )
        fills.extend(batch or [])
        cursor = window_end
    print("  fills", len(fills))
    buy_qty = sell_qty = 0.0
    for trade in fills:
        qty = float(trade.get("qty") or 0)
        if str(trade.get("side")).upper() == "BUY":
            buy_qty += qty
        else:
            sell_qty += qty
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
    print("  buy_qty", buy_qty, "sell_qty", sell_qty)

    info = client.request("GET", "/fapi/v1/exchangeInfo", signed=False)
    for sym in ("TOWNSUSDT", "POPCATUSDT"):
        row = next((x for x in info.get("symbols", []) if x.get("symbol") == sym), None)
        market = None
        if row:
            market = next(
                (
                    f
                    for f in row.get("filters") or []
                    if f.get("filterType") == "MARKET_LOT_SIZE"
                ),
                None,
            )
        print("=== maxQty", sym, json.dumps(market))
except Exception as exc:
    print("exchange failed", str(exc)[:400])
