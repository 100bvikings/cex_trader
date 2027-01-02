#!/usr/bin/env python3
"""Read-only check of why futures shorts rarely open."""
import builtins, json, os, re, sqlite3, sys, time, copy, urllib.request
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = os.environ.get("DIAG_ROOT", "/app")
BASE = os.environ.get("DIAG_BASE", "https://fapi.binance.com")
sys.path.insert(0, ROOT)
_p = builtins.print


def print(*a):
    _p(" ".join(str(x) for x in a).replace("2", "2#"), flush=True)


BJ = timezone(timedelta(hours=8))


def bj(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(BJ).strftime("%m-%d %H:%M")
    except Exception:
        return s


def db_part():
    conn = sqlite3.connect(f"file:{ROOT}/data/trades.db?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    def dump(title, sql, args=()):
        print("===", title)
        try:
            rows = list(conn.execute(sql, args))
            for r in rows:
                print(" ", " | ".join(f"{k}={bj(r[k]) if k.endswith('_t') else r[k]}" for k in r.keys()))
        except Exception as exc:
            print("  failed", exc)

    W = "market='usdt_m' AND exchange='binance'"
    dump("modes", "SELECT mode, exchange, COUNT(*) n, MIN(signal_time) a_t, MAX(signal_time) b_t FROM trade_records WHERE market='usdt_m' GROUP BY 1,2")
    dump("opens all", f"SELECT side, COUNT(*) n, MIN(signal_time) a_t, MAX(signal_time) b_t FROM trade_records WHERE {W} AND side LIKE 'open_%' GROUP BY 1")
    dump("opens by day", f"SELECT date(signal_time,'+8 hours') d, SUM(side='open_long') L, SUM(side='open_short') S FROM trade_records WHERE {W} AND side LIKE 'open_%' AND signal_time>='2026-12-10' GROUP BY 1")
    dump("opens by type since 12-19", f"SELECT side, alert_type, COUNT(*) n FROM trade_records WHERE {W} AND side LIKE 'open_%' AND signal_time>='2026-12-18T16' GROUP BY 1,2 ORDER BY n DESC")
    dump("opens by type last 3d", f"SELECT side, alert_type, COUNT(*) n FROM trade_records WHERE {W} AND side LIKE 'open_%' AND signal_time>='2026-12-29T16' GROUP BY 1,2 ORDER BY n DESC")
    dump("pnl by entry type all", """SELECT o.side, o.alert_type, COUNT(DISTINCT o.id) n, MIN(o.signal_time) a_t, MAX(o.signal_time) b_t,
        ROUND(SUM(c.pnl_usdt),2) pnl FROM trade_records o LEFT JOIN trade_records c ON c.position_id=o.position_id AND c.side LIKE 'close_%'
        WHERE o.market='usdt_m' AND o.exchange='binance' AND o.side LIKE 'open_%' GROUP BY 1,2 ORDER BY 1, n DESC""")
    dump("pnl by entry type since 12-19", """SELECT o.side, o.alert_type, COUNT(DISTINCT o.id) n,
        ROUND(SUM(c.pnl_usdt),2) pnl FROM trade_records o LEFT JOIN trade_records c ON c.position_id=o.position_id AND c.side LIKE 'close_%'
        WHERE o.market='usdt_m' AND o.exchange='binance' AND o.side LIKE 'open_%' AND o.signal_time>='2026-12-18T16' GROUP BY 1,2 ORDER BY n DESC""")
    dump("last shorts", f"SELECT symbol, alert_type, ROUND(score,1) s, signal_time a_t FROM trade_records WHERE {W} AND side='open_short' ORDER BY id DESC LIMIT 8")
    dump("open now", f"SELECT symbol, position_side, entry_time a_t FROM positions WHERE {W} AND status='open'")
    dump("events", "SELECT event_type, side, alert_type, COUNT(*) n FROM strategy_events WHERE event_time>='2026-12-18T16' AND event_type LIKE 'open%' GROUP BY 1,2,3 ORDER BY n DESC LIMIT 30")
    dump("short events", "SELECT event_type, symbol, alert_type, event_time a_t, substr(reason,1,200) r FROM strategy_events WHERE event_time>='2026-12-18T16' AND event_type LIKE 'open%' AND side='SHORT' ORDER BY id DESC LIMIT 15")
    dump("alerts 7d", "SELECT alert_type, alert_level, COUNT(*) n FROM alert_log WHERE signal_time>='2026-12-26' GROUP BY 1,2 ORDER BY n DESC LIMIT 20")
    try:
        c = Counter()
        for r in conn.execute("SELECT side, reason FROM strategy_events WHERE event_time>='2026-12-18T16' AND event_type IN ('open_skip','open_fail')"):
            c[(r[0], re.sub(r"[-+]?\d+(\.\d+)?", "#", (r[1] or ""))[:50])] += 1
        print("=== skip reasons")
        for k, v in c.most_common(12):
            print(" ", v, k)
        c = Counter()
        for r in conn.execute("SELECT reason FROM strategy_events WHERE event_time>='2026-12-18T16' AND event_type='open' AND alert_type='FUT_TECH_LONG'"):
            for k in ("穿三均线向上", "回撤MA", "回踩MA"):
                if k in (r[0] or ""):
                    c[k] += 1
        print("=== tech long ma kinds", dict(c))
        for r in conn.execute("SELECT key, value_json FROM runtime_state WHERE key LIKE '%futures_pump_store%'"):
            v = json.loads(r[1] or "{}")
            print("=== pump store", r[0], len(v), list(v)[:40])
    except Exception as exc:
        print("failed", exc)
    p = Path(ROOT) / "data/config_overrides.yaml"
    print("=== overrides", p.read_text()[:400] if p.exists() else "none")


def get(path):
    time.sleep(0.15)
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return json.loads(r.read())


def market_part():
    import numpy as np
    from core.config import load_config
    from core.models import Candle
    from core import futures_strategy as fs
    from core.trend_context import allow_long, allow_short, classify_htf_trend, htf_classify_kwargs
    from core.indicators import ma_line

    cfg = load_config(f"{ROOT}/config.yaml")
    fut = cfg["trading"]["futures_paper"]
    tech = fut["technical"]
    print("=== cfg", fut["open_triggers"]["short"], {k: tech.get(k) for k in ("min_confluence", "min_confluence_short", "min_signal_count", "min_signal_count_short", "min_move_pct")})
    info = get("/fapi/v1/exchangeInfo")["symbols"]
    ok = {s["symbol"] for s in info if s.get("contractType") == "PERPETUAL" and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING" and s.get("underlyingType", "COIN") == "COIN"}
    tk = [t for t in get("/fapi/v1/ticker/24hr") if t["symbol"] in ok]
    ch = [float(t["priceChangePercent"]) for t in tk]
    print("=== breadth 24h all", len(ch), "up", sum(c > 0 for c in ch), "down", sum(c < 0 for c in ch), "median", round(float(np.median(ch)), 2))
    liq = sorted([t for t in tk if float(t["quoteVolume"]) >= 25e6], key=lambda t: -float(t["quoteVolume"]))
    ch = [float(t["priceChangePercent"]) for t in liq]
    print("=== breadth 24h liq", len(ch), "up", sum(c > 0 for c in ch), "down", sum(c < 0 for c in ch), "median", round(float(np.median(ch)), 2))
    syms = [t["symbol"] for t in liq][: int(os.environ.get("DIAG_N", 50))]
    hours = int(os.environ.get("DIAG_H", 168))
    loose = copy.deepcopy(tech)
    loose["min_confluence_short"] = tech["min_confluence"]
    loose["min_signal_count_short"] = tech["min_signal_count"]
    alt = copy.deepcopy(cfg)
    alt["trading"]["futures_paper"]["technical"]["ma"].update(breakdown_short=True, ma25_reject_ma99_short=True)
    alt["trading"]["futures_paper"]["technical"]["ma"]["require_downtrend_for_short"] = False
    F = Counter(); why = Counter(); now = Counter(); ret = {24: [], 72: [], 168: [], 336: []}
    t0 = time.time()
    norm = lambda s: re.sub(r"\(.*|\d.*", "", s)
    for sym in syms:
        if time.time() - t0 > 480:
            print("time budget hit"); break
        try:
            h1 = [Candle.from_kline(k) for k in get(f"/fapi/v1/klines?symbol={sym}&interval=1h&limit=490")][:-1]
            h4 = [Candle.from_kline(k) for k in get(f"/fapi/v1/klines?symbol={sym}&interval=4h&limit=200")]
        except Exception as e:
            print("fail", sym, e); continue
        if len(h1) < 400 or len(h4) < 190:
            continue
        F["symbols"] += 1
        for n in ret:
            ret[n].append((h1[-1].close / h1[-1 - n].close - 1) * 100)
        if sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):
            print(" ", sym, {n: round(ret[n][-1], 2) for n in ret})
        now["short:" + classify_htf_trend(h4[-140:], **htf_classify_kwargs(cfg, side="SHORT"))] += 1
        now["long:" + classify_htf_trend(h4[-140:], **htf_classify_kwargs(cfg, side="LONG"))] += 1
        closes = np.array([c.close for c in h1])
        M = np.vstack([ma_line(closes, p, kind="sma") for p in (7, 25, 99)])
        hi, lo = M.max(0), M.min(0)
        j = 0
        for i in range(len(h1) - hours, len(h1)):
            while j < len(h4) and h4[j].open_time <= h1[i].open_time:
                j += 1
            tr = h4[max(0, j - 140):j]
            last = tr[-1]
            seg = [c for c in h1[i - 3:i + 1] if c.open_time >= last.open_time]
            tr = tr[:-1] + [Candle(last.open_time, last.open, max(c.high for c in seg), min(c.low for c in seg), h1[i].close, last.volume, last.close_time, last.quote_volume, last.trades, last.taker_buy_volume, last.taker_buy_quote_volume)]
            en = h1[i - 139:i + 1]
            F["bars"] += 1
            stack = (hi[i] - lo[i]) / ((hi[i] + lo[i]) / 2) * 100
            cross = closes[i - 1] >= hi[i - 1] and closes[i] < lo[i]
            if stack <= 0.8: F["s_stack_ok"] += 1
            if cross:
                F["s_cross_any"] += 1
                if stack <= 0.8: F["s_cross_stack"] += 1
            if classify_htf_trend(tr, **htf_classify_kwargs(cfg, side="SHORT")) == "DOWN":
                F["s_htf_down"] += 1
                okm, w = allow_short(entry_candles=en, trend_candles=tr, config=cfg)
                if okm: F["s_filters_ok"] += 1
                else: why["all:" + norm(w)] += 1
            ev = fs.evaluate_futures_technical(en, cfg, symbol=sym, trend_candles=tr)
            for side, hits, sc, keys, fn in (("L", ev.long_hits, ev.long_score, ("穿三均线向上", "回撤MA", "回踩MA"), allow_long), ("S", ev.short_hits, ev.short_score, ("穿三均线向下",), allow_short)):
                sd = "LONG" if side == "L" else "SHORT"
                if not any(h.kind == "ma" and any(k in h.detail for k in keys) for h in hits):
                    continue
                F[side + "1_ma"] += 1
                if any("穿三均线" in h.detail for h in hits): F[side + "1_triple"] += 1
                if any(h.kind == "pattern" for h in hits): F[side + "2_pat"] += 1
                if side == "S":
                    okm, w = fn(entry_candles=en, trend_candles=tr, config=cfg)
                    why["cross:" + ("ok" if okm else norm(w))] += 1
                    if fs._side_ready(ev, sd, loose):
                        F["S3_loose"] += 1
                        if okm: F["S4_loose"] += 1
                    print("  cross", sym, datetime.fromtimestamp(h1[i].open_time / 1000, BJ).strftime("%m-%d %H"), round(sc, 1), len(hits), w, [h.detail for h in hits if h.kind != "ma"])
                if fs._side_ready(ev, sd, tech):
                    F[side + "3_ready"] += 1
                    okm, w = fn(entry_candles=en, trend_candles=tr, config=cfg)
                    if okm and not fs.entry_blocked_by_ma_invalidation(en, side=sd, config=cfg):
                        F[side + "4_final"] += 1
                    else:
                        why[side + ":" + norm(w)] += 1
            if i % 4 == 0:
                F["alt_bars"] += 1
                ev2 = fs.evaluate_futures_technical(en, alt, symbol=sym, trend_candles=tr)
                if any(h.kind == "ma" and ("跌破MA" in h.detail or "上抽MA" in h.detail) for h in ev2.short_hits):
                    F["alt1_ma"] += 1
                    if fs._side_ready(ev2, "SHORT", loose) and allow_short(entry_candles=en, trend_candles=tr, config=cfg)[0]:
                        F["alt4_loose"] += 1
    print("=== funnel", dict(sorted(F.items())))
    print("=== why", why.most_common())
    print("=== now", dict(now))
    for n, v in ret.items():
        if v:
            print(f"=== ret {n}h", "n", len(v), "up", sum(x > 0 for x in v), "down", sum(x < 0 for x in v), "median", round(float(np.median(v)), 2))


if not os.environ.get("DIAG_NODB"):
    try:
        db_part()
    except Exception as e:
        print("db failed", e)
