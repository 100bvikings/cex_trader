#!/usr/bin/env python3
"""Targeted search for profitable strategy — prints progress immediately."""

from __future__ import annotations

import copy
import itertools
import sys
from datetime import datetime, timedelta, timezone

from core.aggressive import apply_aggressive_mode
from core.config import load_config
from scripts.alert_day_replay import AlertDayReplayer
from scripts.hybrid_strategy_backtest import load_alerts_range
from scripts.optimize_strategy import OptimizedReplayer, Params


def deep_merge(base, override):
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v


def simple_overlay(tp, sl, pos, patrol_min_score, disable_trail, tf):
    trail = 999 if disable_trail else 10
    return {
        "trading": {
            "position_by_level": {"S": pos, "A": pos},
            "buy_triggers": {
                "min_score": patrol_min_score if patrol_min_score >= 55 else 58,
                "require_1h_confirm": tf == "1h",
                "require_4h_confirm": tf == "4h",
                "repeat_alert_hours": 0,
            },
        },
        "sell_risk": {
            "take_profit_pct": tp,
            "stop_loss_pct": sl,
            "trailing_stop_pct": trail,
            "min_trail_profit_pct": 8 if not disable_trail else 999,
        },
    }


def run_simple(config, klines, alerts, rs, re, tp, sl, pos, ms, patrol, dt, tf, initial):
    cfg = copy.deepcopy(config)
    cfg["aggressive_mode"] = {**cfg.get("aggressive_mode", {}), "enabled": True}
    deep_merge(cfg["aggressive_mode"], simple_overlay(tp, sl, pos, ms, dt, tf))
    cfg = apply_aggressive_mode(cfg)
    r = AlertDayReplayer(cfg, aggressive=True)
    r._klines = klines
    r.initial = initial
    filt = [a for a in alerts if a.score >= ms] if ms >= 55 else alerts
    if not filt:
        r.close()
        return None
    res = r.replay(
        filt, name="", patrol_interval=patrol,
        require_tf_confirm=tf if tf in ("1h", "4h") else None,
        range_start=rs, range_end=re,
    )
    r.close()
    return res


def run_full(config, klines, alerts, rs, re, p: Params, initial):
    r = OptimizedReplayer(config, params=p)
    r._klines = klines
    r.initial = initial
    res = r.replay(alerts, name="", range_start=rs, range_end=re)
    r.close()
    return res


def main():
    sys.stdout.reconfigure(line_buffering=True)
    config = load_config()
    start, end = "2026-08-09", "2026-08-18"
    initial = 1500.0
    sd = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ed = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    rs, re = sd - timedelta(hours=30), ed + timedelta(days=1, hours=6)
    alerts = load_alerts_range("data/trades.db", start, end)
    symbols = sorted({a.symbol for a in alerts})
    print(f"搜索 {start}~{end} | 告警 {len(alerts)} | 币种 {len(symbols)}", flush=True)

    loader = AlertDayReplayer(config, aggressive=True)
    for sym in symbols:
        loader._ensure_klines(sym, "5m", rs, re)
        loader._ensure_klines(sym, "1h", rs, re)
        loader._ensure_klines(sym, "4h", rs, re)
    klines = loader._klines
    loader.close()

    profitable = []
    best_loss = (-999.0, None)

    grid = list(itertools.product(
        [4, 5, 6, 7, 8, 10, 12, 15, 20],       # tp
        [5, 6, 7, 8, 10, 12],                   # sl
        [0.03, 0.05, 0.08],                       # pos
        [55, 58, 60, 62, 65, 68, 70, 75, 80],   # min_score
        ["5m", "1h", "4h"],                       # patrol
        [True, False],                            # disable_trail
        [None, "1h", "4h"],                       # tf
    ))
    print(f"简单回放 {len(grid)} 组...", flush=True)

    for i, (tp, sl, pos, ms, patrol, dt, tf) in enumerate(grid):
        if tf == "4h" and patrol == "5m":
            continue
        res = run_simple(config, klines, alerts, rs, re, tp, sl, pos, ms, patrol, dt, tf, initial)
        if res is None or res.buy_fills == 0:
            continue
        ret = res.return_pct
        item = (ret, res.final, res.buy_fills, tp, sl, pos, ms, patrol, dt, tf, res)
        if ret > 0:
            profitable.append(item)
        elif ret > best_loss[0]:
            best_loss = (ret, item)
        if (i + 1) % 500 == 0:
            print(f"  {i+1} done | 盈利 {len(profitable)} | best_loss {best_loss[0]:+.2f}%", flush=True)

    profitable.sort(key=lambda x: x[0], reverse=True)
    print(f"\n简单回放完成 | 盈利 {len(profitable)} 组", flush=True)

    if profitable:
        print("\n=== 盈利 TOP 15 (简单回放) ===", flush=True)
        for row in profitable[:15]:
            ret, final, fills, tp, sl, pos, ms, patrol, dt, tf, _ = row
            print(
                f"{ret:>+6.2f}% {final:>8.2f} n={fills} "
                f"TP{tp} SL{sl} pos{pos*100:.0f}% sc{ms} {patrol} "
                f"trail={'off' if dt else 'on'} tf={tf or '-'}",
                flush=True,
            )

    # refine around top profitable + probe full rules
    seeds = profitable[:5] if profitable else ([best_loss[1]] if best_loss[1] else [])
    if not seeds:
        print("无成交", flush=True)
        return

    print("\n=== 全规则加固验证 ===", flush=True)
    validated = []
    for row in seeds:
        _, _, _, tp, sl, pos, ms, patrol, dt, tf, _ = row
        for rep, sdr, fao in itertools.product([0, 6], [True, False], [True, False]):
            p = Params(
                take_profit_pct=tp, stop_loss_pct=sl, position_pct=pos,
                min_score=max(ms, 58), patrol_interval=patrol,
                disable_trailing=dt,
                require_1h_confirm=tf == "1h",
                require_4h_confirm=tf == "4h",
                repeat_alert_hours=rep,
                same_day_no_rebuy=sdr,
                first_alert_only=fao,
            )
            vr = run_full(config, klines, alerts, rs, re, p, initial)
            if vr.buy_fills == 0:
                continue
            validated.append((vr.return_pct, vr.final, vr.buy_fills, p, vr))

    validated.sort(key=lambda x: x[0], reverse=True)
    prof2 = [v for v in validated if v[0] > 0]

    print(f"全规则验证 {len(validated)} | 仍盈利 {len(prof2)}", flush=True)
    show = prof2[:10] if prof2 else validated[:5]
    for ret, final, fills, p, vr in show:
        print(
            f"{ret:>+6.2f}% {final:>8.2f} n={fills} "
            f"TP{p.take_profit_pct} SL{p.stop_loss_pct} pos{p.position_pct*100:.0f}% "
            f"sc{p.min_score} {p.patrol_interval} rep={p.repeat_alert_hours} "
            f"sdr={p.same_day_no_rebuy} fao={p.first_alert_only} trail={'off' if p.disable_trailing else 'on'}",
            flush=True,
        )
        for t in vr.closed:
            if t.exit_type != "MARK_END":
                print(f"    {t.symbol} {t.pnl_pct:+.1f}% ({t.pnl_usdt:+.2f}U) [{t.exit_type}]", flush=True)

    if prof2:
        ret, final, fills, p, vr = prof2[0]
        print(f"\n{'='*60}", flush=True)
        print(f"找到盈利方案: {ret:+.2f}% | 1500 -> {final:.2f} U | 成交 {fills}", flush=True)
        print(
            f"TP={p.take_profit_pct}% SL={p.stop_loss_pct}% 仓位={p.position_pct*100:.0f}% "
            f"min_score={p.min_score} 巡检={p.patrol_interval} "
            f"repeat={p.repeat_alert_hours}h same_day_no_rebuy={p.same_day_no_rebuy} "
            f"first_alert_only={p.first_alert_only} trailing={'关' if p.disable_trailing else '开'}",
            flush=True,
        )
        # daily
        print("\n逐日:", flush=True)
        wins = 0
        for d in ["2026-08-09","2026-08-10","2026-08-11","2026-08-12","2026-08-13",
                  "2026-08-14","2026-08-15","2026-08-16","2026-08-17","2026-08-18"]:
            ddt = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            da = load_alerts_range("data/trades.db", d, d)
            if not da:
                continue
            dr = run_full(config, klines, da, ddt - timedelta(hours=30), ddt + timedelta(days=1, hours=6), p, initial)
            if dr.return_pct > 0:
                wins += 1
            print(f"  {d} {dr.return_pct:>+6.2f}% (fills={dr.buy_fills})", flush=True)
        print(f"盈利日 {wins}/10", flush=True)
    else:
        # try extended: longer history proxy — lower min_score with tight TP
        print("\n全规则仍无盈利，探测极端参数...", flush=True)
        extra = []
        for tp, sl, ms in itertools.product([3, 4, 5, 6], [4, 5, 6, 8], [70, 75, 80, 85]):
            p = Params(
                take_profit_pct=tp, stop_loss_pct=sl, position_pct=0.03,
                min_score=ms, patrol_interval="5m",
                disable_trailing=True, require_1h_confirm=False,
                repeat_alert_hours=6, same_day_no_rebuy=True, first_alert_only=True,
            )
            vr = run_full(config, klines, alerts, rs, re, p, initial)
            if vr.buy_fills:
                extra.append((vr.return_pct, vr.final, vr.buy_fills, p, vr))
        extra.sort(key=lambda x: x[0], reverse=True)
        prof3 = [e for e in extra if e[0] > 0]
        if prof3:
            ret, final, fills, p, vr = prof3[0]
            print(f"极端参数盈利: {ret:+.2f}% fills={fills} TP{p.take_profit_pct} SL{p.stop_loss_pct} sc{p.min_score}", flush=True)
        else:
            top = validated[0] if validated else None
            if top:
                print(f"仍无盈利。最接近: {top[0]:+.2f}% TP{top[3].take_profit_pct} SL{top[3].stop_loss_pct}", flush=True)


if __name__ == "__main__":
    main()
