#!/usr/bin/env python3
"""Read-only check of the TOWNS position and recent close failures."""
import builtins, json, sqlite3, sys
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
        for r in conn.execute(sql, args):
            d = {k: (round(r[k], 6) if isinstance(r[k], float) else (str(r[k])[:400] if isinstance(r[k], str) else r[k])) for k in r.keys()}
            print(" ", json.dumps(d, ensure_ascii=False))
    except Exception as exc:
        print("  failed", exc)

dump("open positions", "SELECT * FROM positions WHERE status='open'")
dump("TOWNS trades", "SELECT id,side,price,quantity,cost_usdt,fee_usdt,pnl_usdt,pnl_pct,alert_type,signal_time,position_id,exchange_order_id,order_no FROM trade_records WHERE symbol='TOWNSUSDT' ORDER BY id")
dump("TOWNS events", "SELECT id,event_time,event_type,side,alert_type,price,pnl_pct,peak_pnl_pct,close_pct,substr(reason,1,200) reason,substr(details_json,1,300) details FROM strategy_events WHERE symbol='TOWNSUSDT' ORDER BY id DESC LIMIT 60")
dump("TOWNS runtime", "SELECT key,value_json FROM runtime_state WHERE key LIKE '%1644%' OR value_json LIKE '%TOWNS%'")
dump("recent closes", "SELECT id,symbol,side,alert_type,price,quantity,pnl_usdt,signal_time FROM trade_records WHERE market='usdt_m' AND side LIKE 'close_%' ORDER BY id DESC LIMIT 8")
dump("recent trades any", "SELECT id,symbol,side,signal_time FROM trade_records ORDER BY id DESC LIMIT 3")

try:
    from core.config_manager import ConfigManager
    from trading.mode_util import trading_mode
    cfg = ConfigManager(Path("/app/config.yaml")).get_effective()
    mode = trading_mode(cfg)
    print("=== mode", mode, "now", datetime.now(timezone.utc).isoformat())
    if mode == "binance_demo":
        from trading.binance_signed import BinanceSignedClient, demo_futures_base_url, resolve_demo_credentials
        k, s = resolve_demo_credentials()
        c = BinanceSignedClient(api_key=k, api_secret=s, base_url=demo_futures_base_url())
        print("=== exchange positions")
        rows = c.request("GET", "/fapi/v2/positionRisk", signed=True)
        for r in rows:
            if float(r.get("positionAmt") or 0):
                print(" ", json.dumps(r))
        for sym in sorted({r["symbol"] for r in rows if float(r.get("positionAmt") or 0)} | {"TOWNSUSDT"}):
            print("=== exchange", sym)
            try:
                print("  account pos", json.dumps([p for p in c.request("GET", "/fapi/v2/positionRisk", {"symbol": sym}, signed=True)]))
            except Exception as exc:
                print("  pos failed", str(exc)[:200])
            try:
                info = c.request("GET", "/fapi/v1/exchangeInfo", signed=False)
                row = next((x for x in info.get("symbols", []) if x.get("symbol") == sym), None)
                print("  info", json.dumps({k2: row.get(k2) for k2 in ("status", "quantityPrecision", "pricePrecision", "filters")} if row else None)[:900])
            except Exception as exc:
                print("  info failed", str(exc)[:200])
            try:
                print("  price", c.request("GET", "/fapi/v1/ticker/price", {"symbol": sym}))
            except Exception as exc:
                print("  price failed", str(exc)[:200])
            try:
                tr = c.request("GET", "/fapi/v1/userTrades", {"symbol": sym, "limit": 50}, signed=True)
                for t in tr[-20:]:
                    print("  fill", datetime.fromtimestamp(t["time"] / 1000, timezone.utc).isoformat(), t["side"], t["positionSide"], t["qty"], t["price"], t["realizedPnl"], t["orderId"])
            except Exception as exc:
                print("  fills failed", str(exc)[:200])
            try:
                oo = c.request("GET", "/fapi/v1/openOrders", {"symbol": sym}, signed=True)
                print("  openOrders", json.dumps(oo)[:500])
            except Exception as exc:
                print("  orders failed", str(exc)[:200])
except Exception as exc:
    print("exchange failed", str(exc)[:300])

import httpx
for path in ("/health",):
    try:
        r = httpx.get("http://monitor:8080" + path, timeout=5)
        print("=== monitor health", r.status_code, r.text[:600])
    except Exception as exc:
        print("health failed", str(exc)[:200])
try:
    r = httpx.get("http://monitor:8081/internal/positions", timeout=5)
    print("=== internal positions", r.status_code, r.text[:300])
except Exception as exc:
    print("internal failed", str(exc)[:200])
