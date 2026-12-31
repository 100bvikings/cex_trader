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
    "futures close pnl by day",
    """SELECT substr(signal_time,1,10) day,
              COUNT(*) n,
              SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) wins,
              ROUND(SUM(pnl_usdt),2) pnl,
              ROUND(SUM(CASE WHEN pnl_usdt>0 THEN pnl_usdt ELSE 0 END),2) win_pnl,
              ROUND(SUM(CASE WHEN pnl_usdt<0 THEN pnl_usdt ELSE 0 END),2) loss_pnl
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-17'
       GROUP BY 1 ORDER BY 1""",
)
dump(
    "futures close pnl by alert 14d",
    """SELECT COALESCE(alert_type,'') alert_type,
              COUNT(*) n,
              SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) wins,
              ROUND(SUM(pnl_usdt),2) pnl,
              ROUND(AVG(pnl_usdt),2) avg_pnl
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-17'
       GROUP BY 1 ORDER BY pnl""",
)
dump(
    "futures close pnl by symbol 14d",
    """SELECT symbol, COUNT(*) n, ROUND(SUM(pnl_usdt),2) pnl
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-17'
       GROUP BY 1 ORDER BY pnl LIMIT 15""",
)
dump(
    "close pnl by entry alert 14d",
    """SELECT COALESCE(o.alert_type,'') entry_type,
              COUNT(*) close_rows,
              ROUND(SUM(c.pnl_usdt),2) pnl
       FROM trade_records c
       JOIN trade_records o
         ON o.position_id=c.position_id AND o.side LIKE 'open_%'
       WHERE c.market='usdt_m' AND c.side LIKE 'close_%' AND c.signal_time>='2026-12-17'
       GROUP BY 1 ORDER BY pnl""",
)
dump(
    "pump opens by score 14d",
    """SELECT CASE
                WHEN score>=94 THEN '94+'
                WHEN score>=92 THEN '92-94'
                WHEN score>=90 THEN '90-92'
                WHEN score>=88 THEN '88-90'
                WHEN score>=80 THEN '80-88'
                ELSE '<80'
              END bucket,
              COUNT(*) opens,
              ROUND(AVG(score),1) avg_score,
              MIN(signal_time) first_open,
              MAX(signal_time) last_open
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'open_%' AND signal_time>='2026-12-17'
         AND alert_type='PUMP_USDT_M'
       GROUP BY 1 ORDER BY 1""",
)
dump(
    "pump opens score below 88 14d",
    """SELECT symbol, ROUND(score,1) score, alert_level, signal_time
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'open_%' AND signal_time>='2026-12-17'
         AND alert_type='PUMP_USDT_M' AND COALESCE(score,0)<88
       ORDER BY signal_time""",
)
dump(
    "low score pump opens vs alert_log",
    """SELECT t.symbol, ROUND(t.score,1) trade_score, t.signal_time trade_time,
              ROUND(a.score,1) alert_score, a.alert_type, a.alert_level, a.signal_time alert_time
       FROM trade_records t
       LEFT JOIN alert_log a
         ON a.symbol=t.symbol
        AND a.signal_time<=t.signal_time
        AND a.signal_time>=datetime(t.signal_time, '-3 hours')
       WHERE t.market='usdt_m' AND t.side LIKE 'open_%' AND t.signal_time>='2026-12-29'
         AND t.alert_type='PUMP_USDT_M' AND COALESCE(t.score,0)<88
       ORDER BY t.signal_time, a.signal_time""",
)
dump(
    "low score pump open events",
    """SELECT symbol, ROUND(score,1) score, event_type, event_time, substr(reason,1,180) reason
       FROM strategy_events
       WHERE event_time>='2026-12-29' AND symbol IN (
              SELECT symbol FROM trade_records
              WHERE market='usdt_m' AND side LIKE 'open_%' AND signal_time>='2026-12-29'
                AND alert_type='PUMP_USDT_M' AND COALESCE(score,0)<88
            )
         AND event_type IN ('open','open_skip','patrol_exit')
       ORDER BY event_time LIMIT 40""",
)
dump(
    "pump open mode vs close pnl 14d",
    """SELECT CASE
                WHEN e.reason LIKE '告警回撤开多%' THEN 'pullback'
                WHEN e.reason LIKE '告警跟多%' THEN 'follow'
                ELSE COALESCE(e.reason, 'no_event')
              END mode,
              COUNT(DISTINCT o.id) opens,
              ROUND(SUM(c.pnl_usdt),2) close_pnl
       FROM trade_records o
       LEFT JOIN strategy_events e
         ON e.symbol=o.symbol AND e.event_type='open' AND e.event_time=o.signal_time
       LEFT JOIN trade_records c
         ON c.position_id=o.position_id AND c.side LIKE 'close_%'
       WHERE o.market='usdt_m' AND o.side LIKE 'open_%' AND o.signal_time>='2026-12-17'
         AND o.alert_type='PUMP_USDT_M'
       GROUP BY 1 ORDER BY close_pnl""",
)
dump(
    "pump entry score vs close pnl 14d",
    """SELECT CASE
                WHEN o.score>=94 THEN '94+'
                WHEN o.score>=92 THEN '92-94'
                WHEN o.score>=90 THEN '90-92'
                WHEN o.score>=88 THEN '88-90'
                ELSE '<88'
              END bucket,
              COUNT(*) close_rows,
              ROUND(SUM(c.pnl_usdt),2) pnl,
              ROUND(AVG(o.score),1) avg_score
       FROM trade_records c
       JOIN trade_records o
         ON o.position_id=c.position_id AND o.side LIKE 'open_%'
       WHERE c.market='usdt_m' AND c.side LIKE 'close_%' AND c.signal_time>='2026-12-17'
         AND o.alert_type='PUMP_USDT_M'
       GROUP BY 1 ORDER BY 1""",
)
dump(
    "close pnl inside vs outside backtest universe 14d",
    """SELECT CASE WHEN symbol IN (
                'BTCUSDT','ETHUSDT','SOLUSDT','BNBUSDT','XRPUSDT','DOGEUSDT','ADAUSDT','AVAXUSDT',
                'LINKUSDT','LTCUSDT','DOTUSDT','TRXUSDT','SUIUSDT','NEARUSDT','APTUSDT','ARBUSDT',
                'OPUSDT','FILUSDT','1000PEPEUSDT','WIFUSDT','BCHUSDT','ETCUSDT','UNIUSDT','AAVEUSDT',
                'ATOMUSDT','INJUSDT','TIAUSDT','SEIUSDT','JUPUSDT','ENAUSDT','ONDOUSDT','WLDUSDT',
                'TAOUSDT','RENDERUSDT','FETUSDT','1000BONKUSDT','1000SHIBUSDT','HBARUSDT','ICPUSDT',
                'STXUSDT','LDOUSDT','CRVUSDT','TONUSDT','ORDIUSDT','PENDLEUSDT','GALAUSDT','SANDUSDT',
                'AXSUSDT','APEUSDT','DYDXUSDT','PYTHUSDT','JTOUSDT','STRKUSDT','ZROUSDT','EIGENUSDT',
                'TRUMPUSDT','PENGUUSDT','VIRTUALUSDT','HYPEUSDT','KAITOUSDT','FARTCOINUSDT','POPCATUSDT',
                'MOODENGUSDT','GOATUSDT','NEIROUSDT','TURBOUSDT','1000FLOKIUSDT','BOMEUSDT'
              ) THEN 'in_universe' ELSE 'outside_universe' END bucket,
              COUNT(*) n,
              SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) wins,
              ROUND(SUM(pnl_usdt),2) pnl,
              ROUND(SUM(CASE WHEN pnl_usdt>0 THEN pnl_usdt ELSE 0 END),2) win_pnl,
              ROUND(SUM(CASE WHEN pnl_usdt<0 THEN pnl_usdt ELSE 0 END),2) loss_pnl
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-17'
       GROUP BY 1 ORDER BY 1""",
)
dump(
    "close pnl excluding POPCAT TOWNS 14d",
    """SELECT COUNT(*) n,
              SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) wins,
              ROUND(SUM(pnl_usdt),2) pnl,
              ROUND(SUM(CASE WHEN pnl_usdt>0 THEN pnl_usdt ELSE 0 END),2) win_pnl,
              ROUND(SUM(CASE WHEN pnl_usdt<0 THEN pnl_usdt ELSE 0 END),2) loss_pnl
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-17'
         AND symbol NOT IN ('POPCATUSDT','TOWNSUSDT')""",
)
dump(
    "futures closes 14d totals",
    """SELECT COUNT(*) n,
              SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) wins,
              ROUND(SUM(pnl_usdt),2) pnl,
              ROUND(SUM(CASE WHEN pnl_usdt>0 THEN pnl_usdt ELSE 0 END),2) win_pnl,
              ROUND(SUM(CASE WHEN pnl_usdt<0 THEN pnl_usdt ELSE 0 END),2) loss_pnl
       FROM trade_records
       WHERE market='usdt_m' AND side LIKE 'close_%' AND signal_time>='2026-12-17'""",
)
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
dump(
    "POPCAT alerts today",
    "SELECT id,alert_type,alert_level,signal_time,price,substr(message,1,180) message,signal_source FROM alert_log WHERE symbol LIKE 'POPCAT%' AND signal_time>='2026-12-31' ORDER BY id",
)
dump(
    "POPCAT upbit alerts today",
    "SELECT id,alert_type,signal_time,price,substr(message,1,180) message FROM alert_log WHERE symbol LIKE 'POPCAT%' AND signal_time>='2026-12-31' AND (alert_type LIKE '%UPBIT%' OR IFNULL(signal_source,'') LIKE '%upbit%') ORDER BY id",
)
dump(
    "all upbit listing alerts today",
    "SELECT id,symbol,alert_type,signal_time,price,signal_source FROM alert_log WHERE signal_time>='2026-12-31' AND (alert_type LIKE '%UPBIT%' OR IFNULL(signal_source,'') LIKE '%upbit%' OR message LIKE '%UPBIT%') ORDER BY id",
)
dump(
    "alerts 29340-29350",
    "SELECT id,symbol,alert_type,signal_time,signal_source FROM alert_log WHERE id BETWEEN 29340 AND 29350 ORDER BY id",
)
dump("open now", "SELECT id,symbol,market,quantity,status FROM positions WHERE status='open'")
dump(
    "upbit runtime",
    "SELECT key, value_json, updated_at FROM runtime_state WHERE key LIKE 'upbit_%' ORDER BY key",
)
dump("runtime count", "SELECT COUNT(*) n FROM runtime_state")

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

print("=== POPCAT 1m candles 11:50-12:40 Beijing")
try:
    import urllib.request
    from datetime import timedelta

    start = int(datetime(2026, 12, 31, 3, 50, tzinfo=timezone.utc).timestamp() * 1000)
    url = (
        "https://fapi.binance.com/fapi/v1/klines"
        f"?symbol=POPCATUSDT&interval=1m&startTime={start}&limit=55"
    )
    with urllib.request.urlopen(url, timeout=20) as resp:
        rows = json.loads(resp.read().decode())
    bj = timezone(timedelta(hours=8))
    print("  rows", len(rows))
    for row in rows:
        t = datetime.fromtimestamp(row[0] / 1000, bj)
        o, h, l, c = (float(row[1]), float(row[2]), float(row[3]), float(row[4]))
        print(f"  {t.strftime('%H:%M')} o={o:.5f} h={h:.5f} l={l:.5f} c={c:.5f}")
except Exception as exc:
    print("  candles failed", str(exc)[:240])
