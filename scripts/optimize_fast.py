#!/usr/bin/env python3
"""Fast grid search using simplified replay, then validate winners."""

from __future__ import annotations

import copy
import itertools
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from core.aggressive import apply_aggressive_mode
from core.config import load_config
from scripts.alert_day_replay import AlertDayReplayer, AlertRow
from scripts.hybrid_strategy_backtest import load_alerts_range
from scripts.optimize_strategy import OptimizedReplayer, Params


@dataclass
class FastParams:
    tp: float
    sl: float
    pos: float
    patrol: str
    min_score: float
    disable_trail: bool
    tf_confirm: str | None = None  # None, "1h", "4h"


def load_alerts(db: str, start: str, end: str) -> list[AlertRow]:
    return load_alerts_range(db, start, end)


def fast_overlay(p: FastParams) -> dict:
    trail = 999 if p.disable_trail else 12
    min_trail = 999 if p.disable_trail else 12
    o = {
        "aggressive_mode": {
            "trading": {
                "position_by_level": {"S": p.pos, "A": p.pos},
                "buy_triggers": {
                    "min_score": p.min_score,
                    "require_1h_confirm": p.tf_confirm == "1h",
                    "require_4h_confirm": p.tf_confirm == "4h",
                    "repeat_alert_hours": 0,
                },
            },
            "sell_risk": {
                "take_profit_pct": p.tp,
                "stop_loss_pct": p.sl,
                "trailing_stop_pct": trail,
                "min_trail_profit_pct": min_trail,
            },
        }
    }
    return o


def deep_merge(base, override):
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def run_fast(config, cached_replayer, alerts, rs, re, p: FastParams, initial=1500.0):
    cfg = copy.deepcopy(config)
    cfg["aggressive_mode"] = {**cfg.get("aggressive_mode", {}), "enabled": True}
    deep_merge(cfg["aggressive_mode"], fast_overlay(p).get("aggressive_mode", {}))
    cfg = apply_aggressive_mode(cfg)
    r = AlertDayReplayer(cfg, aggressive=True)
    r._klines = cached_replayer._klines
    r.initial = initial
    result = r.replay(
        alerts,
        name="",
        patrol_interval=p.patrol,
        require_tf_confirm=p.tf_confirm if p.tf_confirm in ("1h", "4h") else None,
        range_start=rs,
        range_end=re,
    )
    r.close()
    return result


def main():
    config = load_config()
    start, end = "2026-08-09", "2026-08-18"
    initial = 1500.0
    start_dt = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end_dt = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    rs = start_dt - timedelta(hours=30)
    re = end_dt + timedelta(days=1, hours=6)
    alerts = load_alerts("data/trades.db", start, end)
    symbols = sorted({a.symbol for a in alerts})
    print(f"FAST搜索 {start}~{end} | 告警{len(alerts)} | 币种{len(symbols)}")

    loader = AlertDayReplayer(config, aggressive=True)
    for sym in symbols:
        loader._ensure_klines(sym, "5m", rs, re)
        loader._ensure_klines(sym, "1h", rs, re)
        loader._ensure_klines(sym, "4h", rs, re)

    candidates: list[FastParams] = []
    for tp, sl, pos, patrol, ms, dt, tf in itertools.product(
        [4, 5, 6, 8, 10, 12, 15, 20, 25],
        [5, 6, 8, 10, 12, 15],
        [0.03, 0.05, 0.08, 0.10],
        ["5m", "1h", "4h"],
        [0, 55, 58, 60, 62, 65, 70, 75],
        [True, False],
        [None, "1h", "4h"],
    ):
        if sl > tp * 2 and tp <= 10:
            continue
        candidates.append(FastParams(tp, sl, pos, patrol, ms, dt, tf))

    print(f"候选 {len(candidates)} ...")
    profitable = []
    best = None
    best_ret = -999.0

    for i, p in enumerate(candidates):
        if p.min_score > 0:
            filtered = [a for a in alerts if a.score >= p.min_score]
        else:
            filtered = alerts
        if not filtered:
            continue
        result = run_fast(config, loader, filtered, rs, re, p, initial)
        if result.buy_fills == 0:
            continue
        ret = result.return_pct
        if ret > best_ret:
            best_ret = ret
            best = (p, result)
        if ret > 0:
            profitable.append((ret, result.final, result.buy_fills, p, result))

        if (i + 1) % 2000 == 0:
            print(f"  {i+1}/{len(candidates)} 盈利{len(profitable)} 当前最佳{best_ret:+.2f}%")

    loader.close()
    profitable.sort(key=lambda x: x[0], reverse=True)

    print(f"\n有效扫描完成 | 盈利方案 {len(profitable)}")
    print("\n=== FAST TOP 20 ===")
    for ret, final, fills, p, _ in profitable[:20]:
        print(
            f"{ret:>+6.2f}% {final:>8.2f} fills={fills} "
            f"TP{p.tp:.0f} SL{p.sl:.0f} pos{p.pos*100:.0f}% {p.patrol} "
            f"ms={p.min_score:.0f} trail={'off' if p.disable_trail else 'on'} tf={p.tf_confirm}"
        )

    if not profitable and best:
        p, r = best
        print(f"\n无盈利。最佳仍亏损: {best_ret:+.2f}% TP{p.tp} SL{p.sl} ...")
        return

    if not profitable:
        print("无任何成交盈利组合")
        return

    # validate top 3 with full hybrid rules
    print("\n=== 全规则验证 TOP3 ===")
    for ret, final, fills, fp, _ in profitable[:3]:
        hp = Params(
            name="validate",
            take_profit_pct=fp.tp,
            stop_loss_pct=fp.sl,
            position_pct=fp.pos,
            min_score=max(fp.min_score, 58),
            patrol_interval=fp.patrol,
            disable_trailing=fp.disable_trail,
            require_1h_confirm=fp.tf_confirm == "1h",
            require_4h_confirm=fp.tf_confirm == "4h",
            repeat_alert_hours=6,
            same_day_no_rebuy=True,
        )
        rep = OptimizedReplayer(config, params=hp)
        rep._klines = loader._klines
        rep.initial = initial
        vr = rep.replay(alerts, name="v", range_start=rs, range_end=re)
        rep.close()
        print(
            f"FAST {ret:+.2f}% -> FULL {vr.return_pct:+.2f}% fills={vr.buy_fills} "
            f"TP{fp.tp} SL{fp.sl} {fp.patrol} ms={fp.min_score}"
        )
        if vr.closed:
            for t in vr.closed[:6]:
                print(f"    {t.symbol} {t.pnl_pct:+.1f}% ({t.pnl_usdt:+.2f}U) [{t.exit_type}]")

    top = profitable[0]
    fp = top[3]
    print(f"\n>>> 推荐方案: TP={fp.tp}% SL={fp.sl}% 仓位={fp.pos*100:.0f}% "
          f"巡检={fp.patrol} min_score={fp.min_score} trailing={'关' if fp.disable_trail else '开'} "
          f"确认={fp.tf_confirm or '无'}")
    print(f">>> 10日收益 {top[0]:+.2f}% | 1500U -> {top[1]:.2f}U | 成交{top[2]}笔")


if __name__ == "__main__":
    main()
