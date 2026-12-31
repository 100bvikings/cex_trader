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
dump("oversize local opens", "SELECT id,symbol,side,alert_type,signal_time,quantity,cost_usdt FROM trade_records WHERE market='usdt_m' AND side LIKE 'open_%' AND cost_usdt>150 ORDER BY id DESC LIMIT 20")
dump("POPCAT trades", "SELECT id,side,price,quantity,cost_usdt,alert_type,signal_time,position_id,exchange_order_id FROM trade_records WHERE symbol='POPCATUSDT' AND signal_time>='2026-12-30' ORDER BY id")
