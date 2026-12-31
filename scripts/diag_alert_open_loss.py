#!/usr/bin/env python3
"""Read-only check of recent futures open sizes."""
import builtins, json, sqlite3, sys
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
            d = {k: (round(r[k], 4) if isinstance(r[k], float) else (str(r[k])[:300] if isinstance(r[k], str) else r[k])) for k in r.keys()}
            print(" ", json.dumps(d, ensure_ascii=False))
    except Exception as exc:
        print("  failed", exc)

SINCE = "2026-12-24"
dump("by type", """SELECT t.alert_type, json_extract(e.details_json,'$.size_mult') mult, COUNT(*) n,
 MIN(t.cost_usdt) min_m, AVG(t.cost_usdt) avg_m, MAX(t.cost_usdt) max_m,
 MIN(t.price*t.quantity) min_n, AVG(t.price*t.quantity) avg_n, MAX(t.price*t.quantity) max_n
 FROM trade_records t LEFT JOIN strategy_events e ON e.position_id=t.position_id AND e.event_type='open'
 WHERE t.market='usdt_m' AND t.side LIKE 'open_%' AND t.signal_time>=? GROUP BY 1,2 ORDER BY n DESC""", (SINCE,))
dump("below 100", """SELECT id,symbol,side,alert_type,signal_time,cost_usdt,price*quantity n,score_breakdown FROM trade_records
 WHERE market='usdt_m' AND side LIKE 'open_%' AND signal_time>=? AND price*quantity<100 ORDER BY id DESC LIMIT 30""", (SINCE,))
dump("recent opens", """SELECT t.id,t.symbol,t.side,t.alert_type,t.signal_time,t.cost_usdt m,t.price*t.quantity n,
 json_extract(t.score_breakdown,'$.leverage') lev, json_extract(e.details_json,'$.size_mult') mult,
 json_extract(e.details_json,'$.margin_usdt') plan_m, substr(e.reason,1,140) reason
 FROM trade_records t LEFT JOIN strategy_events e ON e.position_id=t.position_id AND e.event_type='open'
 WHERE t.market='usdt_m' AND t.side LIKE 'open_%' ORDER BY t.id DESC LIMIT 60""")
dump("recent closes", "SELECT id,symbol,side,alert_type,signal_time,cost_usdt,pnl_usdt,pnl_pct,fee_usdt FROM trade_records WHERE market='usdt_m' AND side LIKE 'close_%' ORDER BY id DESC LIMIT 10")
dump("pnl nulls", "SELECT side, COUNT(*) n, SUM(pnl_pct IS NOT NULL AND pnl_usdt IS NULL) missing_amt, SUM(pnl_usdt IS NOT NULL AND pnl_pct IS NULL) missing_pct FROM trade_records WHERE market='usdt_m' GROUP BY side")
dump("open positions", "SELECT id,symbol,position_side,entry_time,entry_cost_usdt,margin_usdt,leverage,quantity*entry_price n FROM positions WHERE status='open'")
dump("size skips", "SELECT substr(reason,1,60) r, COUNT(*) n FROM strategy_events WHERE event_type='open_skip' AND event_time>=? AND reason LIKE '%名义%' GROUP BY 1 ORDER BY n DESC LIMIT 10", (SINCE,))

try:
    from core.config_manager import ConfigManager
    from trading.mode_util import trading_mode
    cfg = ConfigManager(Path("/app/config.yaml")).get_effective()
    mode = trading_mode(cfg)
    f = cfg["trading"]["futures_paper"]
    print("=== cfg", mode, {k: f.get(k) for k in ("default_leverage","fixed_margin_usdt","min_notional_usdt","max_notional_usdt","max_open_positions")})
    ov = Path("/app/data/config_overrides.yaml")
    if ov.exists():
        print("=== overrides", " | ".join(l for l in ov.read_text().splitlines() if any(w in l for w in ("margin","notional","leverage","mult"))))
    if mode == "binance_demo":
        from trading.binance_signed import BinanceSignedClient, demo_futures_base_url, resolve_demo_credentials
        k, s = resolve_demo_credentials()
        c = BinanceSignedClient(api_key=k, api_secret=s, base_url=demo_futures_base_url())
        print("=== exchange positions")
        for r in c.request("GET", "/fapi/v2/positionRisk", signed=True):
            if float(r.get("positionAmt") or 0):
                print(" ", json.dumps({x: r.get(x) for x in ("symbol","positionSide","positionAmt","entryPrice","notional","leverage","isolatedMargin")}))
        print("=== exchange fills")
        for t in conn.execute("SELECT id,symbol,exchange_order_id FROM trade_records WHERE market='usdt_m' AND side LIKE 'open_%' AND exchange_order_id IS NOT NULL ORDER BY id DESC LIMIT 8").fetchall():
            try:
                tr = c.request("GET", "/fapi/v1/userTrades", {"symbol": t["symbol"], "orderId": t["exchange_order_id"]}, signed=True)
                print(" ", t["id"], t["symbol"], round(sum(float(x["quoteQty"]) for x in tr), 2))
            except Exception as exc:
                print("  failed", str(exc)[:150])
except Exception as exc:
    print("cfg/exchange failed", str(exc)[:200])
