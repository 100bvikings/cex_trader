#!/usr/bin/env python3
"""Read-only check of today's Upbit ICNT/MAGMA/FRAX listing trades."""
import builtins, json, sqlite3, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/app")
_p = builtins.print
def print(*a):
    _p(" ".join(str(x) for x in a).replace("2", "2#"))

SYMS = ("ICNTUSDT", "MAGMAUSDT", "FRAXUSDT", "INCTUSDT")
SINCE = "2026-12-29"
START_MS = int(datetime(2026, 12, 29, 4, 0, tzinfo=timezone.utc).timestamp() * 1000)
def ts(ms):
    return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).isoformat()

conn = sqlite3.connect("/app/data/trades.db")
conn.row_factory = sqlite3.Row

def dump(title, sql, args=()):
    print("===", title)
    try:
        for r in conn.execute(sql, args):
            d = {k: (str(r[k])[:700] if isinstance(r[k], str) else r[k]) for k in r.keys()}
            print(" ", json.dumps(d, ensure_ascii=False))
    except Exception as exc:
        print("  failed", exc)

q = ",".join("?" * len(SYMS))
dump("upbit alerts", "SELECT * FROM alert_log WHERE alert_type='UPBIT_LISTING' ORDER BY id DESC LIMIT 6")
dump("alerts", f"SELECT id,symbol,alert_type,alert_level,signal_time,trade_order_no,message FROM alert_log WHERE symbol IN ({q}) AND signal_time>=? ORDER BY id LIMIT 80", (*SYMS, SINCE))
dump("positions", f"SELECT * FROM positions WHERE symbol IN ({q}) ORDER BY id DESC LIMIT 10", SYMS)
dump("trades", f"SELECT * FROM trade_records WHERE symbol IN ({q}) AND signal_time>=? ORDER BY id", (*SYMS, SINCE))
dump("events", f"SELECT * FROM strategy_events WHERE symbol IN ({q}) AND event_time>=? AND (event_type!='open_skip' OR alert_type='UPBIT_LISTING') ORDER BY id DESC LIMIT 40", (*SYMS, SINCE))
dump("skips", f"SELECT symbol,reason,COUNT(*) n FROM strategy_events WHERE symbol IN ({q}) AND event_time>=? GROUP BY symbol,reason ORDER BY n DESC LIMIT 30", (*SYMS, SINCE))
dump("all opens today", "SELECT id,symbol,position_side,status,entry_time,exit_time FROM positions WHERE entry_time>=? OR status='open' ORDER BY id", (SINCE,))

for f in Path("/app/data").glob("*upbit*"):
    try:
        t = f.read_text()
        print("=== file", f.name, len(t), "tg:2415" in t, "tg:2416" in t, t[-300:])
    except Exception as exc:
        print(f, exc)

try:
    from core.config_manager import ConfigManager
    from trading.mode_util import trading_mode
    from trading.binance_signed import BinanceSignedClient, demo_futures_base_url, resolve_demo_credentials
    cfg = ConfigManager(Path("/app/config.yaml")).get_effective()
    mode = trading_mode(cfg)
    print("=== mode", mode)
    if mode != "binance_demo":
        raise SystemExit("skip exchange")
    k, s = resolve_demo_credentials()
    c = BinanceSignedClient(api_key=k, api_secret=s, base_url=demo_futures_base_url())
    for sym in SYMS[:3]:
        print("=== exchange", sym)
        try:
            for r in c.request("GET", "/fapi/v2/positionRisk", {"symbol": sym}, signed=True):
                print("  pos", json.dumps({x: r.get(x) for x in ("positionSide","positionAmt","entryPrice","markPrice","unRealizedProfit","leverage","updateTime")}))
            tr = c.request("GET", "/fapi/v1/userTrades", {"symbol": sym, "startTime": START_MS, "limit": 1000}, signed=True)
            agg = {}
            for t in tr:
                a = agg.setdefault(t["orderId"], dict(t=ts(t["time"]), side=t["side"], ps=t["positionSide"], qty=0, q=0, pnl=0, fee=0, fa=t["commissionAsset"]))
                a["qty"] += float(t["qty"]); a["q"] += float(t["quoteQty"]); a["pnl"] += float(t["realizedPnl"]); a["fee"] += float(t["commission"])
            for oid, a in agg.items():
                a["avg"] = a["q"] / a["qty"] if a["qty"] else 0
                print("  fill", oid, json.dumps(a))
            inc = c.request("GET", "/fapi/v1/income", {"symbol": sym, "startTime": START_MS, "limit": 1000}, signed=True)
            tot = {}
            for i in inc:
                kk = i["incomeType"] + ":" + i["asset"]
                tot[kk] = tot.get(kk, 0) + float(i["income"])
            print("  income", json.dumps(tot))
        except Exception as exc:
            print("  failed", str(exc)[:200])
except SystemExit as exc:
    print(exc)
except Exception as exc:
    print("exchange failed", str(exc)[:200])

import httpx
for base in ("https://fapi.binance.com", "https://demo-fapi.binance.com"):
    try:
        kl = httpx.get(base + "/fapi/v1/klines", params={"symbol": "ICNTUSDT", "interval": "1m", "startTime": START_MS + 45*60000, "limit": 200}, timeout=15).json()
        print("=== klines", base)
        for r in kl:
            print(" ", ts(r[0])[11:16], r[1], r[2], r[3], r[4])
    except Exception as exc:
        print("klines failed", base, str(exc)[:200])
