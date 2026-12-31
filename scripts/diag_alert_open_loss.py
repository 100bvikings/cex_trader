#!/usr/bin/env python3
"""Read-only check of why the POPCAT close lost about 80%."""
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
                    else (str(r[k])[:360] if isinstance(r[k], str) else r[k])
                )
                for k in r.keys()
            }
            print(" ", json.dumps(d, ensure_ascii=False))
    except Exception as exc:
        print("  failed", exc)


dump(
    "POPCAT positions",
    "SELECT id,status,quantity,entry_price,entry_cost_usdt,margin_usdt,leverage,entry_time,exit_time,peak_price,trough_price,exchange_order_id FROM positions WHERE symbol='POPCATUSDT' ORDER BY id",
)
dump(
    "POPCAT trades",
    "SELECT id,side,price,quantity,cost_usdt,fee_usdt,pnl_usdt,pnl_pct,alert_type,signal_time,position_id,exchange_order_id FROM trade_records WHERE symbol='POPCATUSDT' AND signal_time>='2026-12-31' ORDER BY id",
)
dump(
    "POPCAT events",
    "SELECT id,event_time,event_type,alert_type,price,pnl_pct,substr(reason,1,200) reason FROM strategy_events WHERE symbol='POPCATUSDT' AND event_time>='2026-12-31' ORDER BY id",
)
dump(
    "POPCAT event types",
    "SELECT event_type, COUNT(*) n FROM strategy_events WHERE symbol='POPCATUSDT' GROUP BY event_type",
)
dump(
    "POPCAT trade sides",
    "SELECT side, COUNT(*) n FROM trade_records WHERE symbol='POPCATUSDT' GROUP BY side",
)
dump(
    "opens 04:20-04:50Z",
    "SELECT id,symbol,side,quantity,signal_time,exchange_order_id FROM trade_records WHERE side IN ('open_long','open_short') AND signal_time>='2026-12-31T04:20:00' AND signal_time<'2026-12-31T04:50:00' ORDER BY id",
)
dump(
    "today realized",
    "SELECT ROUND(SUM(pnl_usdt),2) pnl, COUNT(*) n FROM trade_records WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-30T16:00:00'",
)
dump("open now", "SELECT id,symbol,market,quantity,status FROM positions WHERE status='open'")
dump(
    "upbit runtime",
    "SELECT key, value_json, updated_at FROM runtime_state WHERE key LIKE 'upbit_%' AND (key LIKE '%POPCAT%' OR key LIKE '%USDGO%' OR key LIKE '%TURBO%' OR key LIKE 'upbit_open_last:%') ORDER BY key",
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
    start = int(datetime(2026, 12, 31, 4, 0, tzinfo=timezone.utc).timestamp() * 1000)
    end = int(datetime(2026, 12, 31, 6, 0, tzinfo=timezone.utc).timestamp() * 1000)
    trades = client.request(
        "GET",
        "/fapi/v1/userTrades",
        {"symbol": "POPCATUSDT", "startTime": start, "endTime": end, "limit": 1000},
        signed=True,
    )
    print("=== POPCAT fills 04:00-06:00Z", len(trades or []))
    buy = sell = 0.0
    realized = 0.0
    for trade in trades or []:
        qty = float(trade.get("qty") or 0)
        if str(trade.get("side")).upper() == "BUY":
            buy += qty
        else:
            sell += qty
            realized += float(trade.get("realizedPnl") or 0)
        print(
            "  fill",
            datetime.fromtimestamp(trade["time"] / 1000, timezone.utc).isoformat(),
            trade.get("side"),
            trade.get("qty"),
            trade.get("price"),
            trade.get("realizedPnl"),
            trade.get("orderId"),
        )
    print("  buy", buy, "sell", sell, "realized", round(realized, 4))
    rows = client.request("GET", "/fapi/v2/positionRisk", {"symbol": "POPCATUSDT"}, signed=True)
    for row in rows:
        if float(row.get("positionAmt") or 0):
            print("  still open", row.get("positionAmt"), row.get("unRealizedProfit"))
    print("=== exchange POPCAT flat" if not any(float(r.get("positionAmt") or 0) for r in rows) else "")
except Exception as exc:
    print("exchange failed", str(exc)[:400])
