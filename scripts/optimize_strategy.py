#!/usr/bin/env python3
"""Grid search for profitable alert-replay strategies."""

from __future__ import annotations

import copy
import itertools
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from core.config import load_config
from scripts.hybrid_strategy_backtest import HybridStrategyReplayer, load_alerts_range


@dataclass
class Params:
    name: str = ""
    take_profit_pct: float = 12.0
    stop_loss_pct: float = 12.0
    trailing_stop_pct: float = 12.0
    min_trail_profit_pct: float = 12.0
    disable_trailing: bool = False
    position_pct: float = 0.05
    min_score: float = 58.0
    require_1h_confirm: bool = True
    require_4h_confirm: bool = False
    repeat_alert_hours: float = 6.0
    repeat_pullback_4h_pct: float = 2.0
    max_rsi: float = 80.0
    rsi_exempt_min_score: float | None = 90.0
    cooldown_hours: float = 1.0
    cooldown_scope: str = "symbol"
    alert_levels: tuple[str, ...] = ("S", "A")
    patrol_interval: str = "1h"
    max_open: int = 4
    same_day_no_rebuy: bool = False
    first_alert_only: bool = False
    min_score_only_a: bool = False


@dataclass
class SearchState:
    klines_loaded: bool = False
    symbols: list[str] = field(default_factory=list)
    range_start: datetime | None = None
    range_end: datetime | None = None


def build_overlay(p: Params) -> dict[str, Any]:
    trail = 999 if p.disable_trailing else p.trailing_stop_pct
    min_trail = 999 if p.disable_trailing else p.min_trail_profit_pct
    return {
        "aggressive_mode": {
            "trading": {
                "max_open_positions": p.max_open,
                "position_by_level": {"S": p.position_pct, "A": p.position_pct, "B": p.position_pct},
                "stop_buy_after_loss": {
                    "enabled": True,
                    "cooldown_hours": p.cooldown_hours,
                    "min_loss_pct": -5,
                    "scope": p.cooldown_scope,
                },
                "buy_triggers": {
                    "alert_levels": list(p.alert_levels),
                    "require_1h_confirm": p.require_1h_confirm,
                    "require_4h_confirm": p.require_4h_confirm,
                    "repeat_alert_hours": p.repeat_alert_hours,
                    "repeat_pullback_4h_pct": p.repeat_pullback_4h_pct,
                    "max_rsi": p.max_rsi,
                    "rsi_exempt_min_score": p.rsi_exempt_min_score,
                    "min_score": p.min_score,
                    "min_quote_volume_24h": None,
                },
            },
            "sell_risk": {
                "take_profit_pct": p.take_profit_pct,
                "stop_loss_pct": p.stop_loss_pct,
                "trailing_stop_pct": trail,
                "min_trail_profit_pct": min_trail,
            },
        }
    }


class OptimizedReplayer(HybridStrategyReplayer):
    def __init__(self, config, *, params: Params, **kw):
        self.params = params
        super().__init__(config, overlay=build_overlay(params), tiered_tp=False, **kw)
        self._same_day_bought: set[tuple[str, str]] = set()
        self._symbol_first_alert: set[str] = set()

    def _tp_for_alert(self, alert):
        return self.params.take_profit_pct

    def _buy_skip_reason(self, alert, balance, positions, range_start):
        if self.params.same_day_no_rebuy:
            day = alert.signal_time.date().isoformat()
            if (alert.symbol, day) in self._same_day_bought:
                return "same-day no rebuy"
        if self.params.first_alert_only and alert.symbol in self._symbol_first_alert:
            return "not first alert on symbol"
        if self.params.min_score_only_a and alert.alert_level == "A" and alert.score < self.params.min_score:
            return f"A score {alert.score:.1f} < {self.params.min_score}"
        return super()._buy_skip_reason(alert, balance, positions, range_start)

    def replay(self, alerts, **kwargs):
        self._same_day_bought.clear()
        self._symbol_first_alert.clear()
        kwargs.setdefault("patrol_interval", self.params.patrol_interval)
        result = super().replay(alerts, **kwargs)
        for t in result.closed:
            if t.exit_type != "MARK_END":
                self._same_day_bought.add((t.symbol, t.entry_time.date().isoformat()))
        return result

    def _record_pump_alert(self, symbol, signal_time, metrics):
        if symbol not in self._symbol_first_alert:
            self._symbol_first_alert.add(symbol)
        super()._record_pump_alert(symbol, signal_time, metrics)


def preload(replayer: OptimizedReplayer, symbols: list[str], rs: datetime, re: datetime, interval: str) -> None:
    for sym in symbols:
        replayer._ensure_klines(sym, "5m", rs, re)
        replayer._ensure_klines(sym, interval, rs, re)
        if interval != "4h":
            replayer._ensure_klines(sym, "4h", rs, re)


def run_one(
    config: dict,
    alerts: list,
    symbols: list[str],
    rs: datetime,
    re: datetime,
    p: Params,
    initial: float,
    shared: OptimizedReplayer | None = None,
) -> tuple[float, float, int, int, OptimizedReplayer]:
    replayer = shared or OptimizedReplayer(config, params=p)
    replayer.initial = initial
    if shared is None:
        preload(replayer, symbols, rs, re, p.patrol_interval)
    r = replayer.replay(alerts, name=p.name, range_start=rs, range_end=re)
    wins = sum(1 for t in r.closed if t.pnl_usdt > 0 and t.exit_type != "MARK_END")
    losses = sum(1 for t in r.closed if t.pnl_usdt <= 0 and t.exit_type != "MARK_END")
    return r.final, r.return_pct, r.buy_fills, wins, replayer


def gen_candidates() -> list[Params]:
    out: list[Params] = []
    idx = 0

    # Phase 1: coarse grid ( manageable )
    tp_vals = [4, 6, 8, 10, 12, 15, 20, 25]
    sl_vals = [6, 8, 10, 12, 15]
    pos_vals = [0.03, 0.05, 0.08]
    score_vals = [55, 58, 62, 65, 70, 75, 80]
    patrol_vals = ["5m", "1h", "4h"]
    confirm_opts = [(False, False), (True, False), (False, True)]
    repeat_opts = [0, 6]
    flag_sets = [
        {},
        {"same_day_no_rebuy": True},
        {"first_alert_only": True},
        {"disable_trailing": True},
        {"same_day_no_rebuy": True, "disable_trailing": True},
        {"first_alert_only": True, "disable_trailing": True},
    ]

    for tp, sl, pos, ms, patrol, (c1h, c4h), rep, flags in itertools.product(
        tp_vals, sl_vals, pos_vals, score_vals, patrol_vals, confirm_opts, repeat_opts, flag_sets
    ):
        if tp >= 12 and sl < 5:
            continue
        if c4h and patrol == "5m":
            continue
        idx += 1
        out.append(
            Params(
                name=f"c{idx}",
                take_profit_pct=tp,
                stop_loss_pct=sl,
                position_pct=pos,
                min_score=ms,
                require_1h_confirm=c1h,
                require_4h_confirm=c4h,
                repeat_alert_hours=rep,
                patrol_interval=patrol,
                **flags,
            )
        )

    # A-only high score sniper
    for tp, sl, ms, patrol in itertools.product(
        [6, 8, 10, 12, 15], [6, 8, 10], [65, 70, 75, 80], ["5m", "1h"]
    ):
        for rep, sdr, dt in itertools.product([0, 6], [True, False], [True, False]):
            idx += 1
            out.append(
                Params(
                    name=f"a{idx}",
                    take_profit_pct=tp,
                    stop_loss_pct=sl,
                    position_pct=0.05,
                    min_score=ms,
                    alert_levels=("A",),
                    require_1h_confirm=False,
                    repeat_alert_hours=rep,
                    same_day_no_rebuy=sdr,
                    disable_trailing=dt,
                    patrol_interval=patrol,
                )
            )

    # trailing-heavy: let winners run
    for tp, trail, sl in itertools.product([15, 20, 25], [8, 10, 12], [10, 12]):
        for ms in [58, 62, 65]:
            idx += 1
            out.append(
                Params(
                    name=f"t{idx}",
                    take_profit_pct=tp,
                    stop_loss_pct=sl,
                    trailing_stop_pct=trail,
                    min_trail_profit_pct=8,
                    position_pct=0.05,
                    min_score=ms,
                    require_1h_confirm=False,
                    repeat_alert_hours=6,
                    same_day_no_rebuy=True,
                    patrol_interval="1h",
                )
            )

    return out


def main() -> None:
    config = load_config()
    start, end = "2026-08-09", "2026-08-18"
    initial = 1500.0
    start_dt = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end_dt = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    rs = start_dt - timedelta(hours=30)
    re = end_dt + timedelta(days=1, hours=6)

    alerts = load_alerts_range("data/trades.db", start, end)
    symbols = sorted({a.symbol for a in alerts})
    print(f"搜索 {start}~{end} | 告警 {len(alerts)} | 币种 {len(symbols)}")

    candidates = gen_candidates()
    print(f"候选策略 {len(candidates)} 组，开始搜索...\n")

    best: list[tuple[float, Params, float, int, int]] = []
    profitable: list[tuple[float, Params, float, int, int]] = []

    # preload with widest kline needs
    base = OptimizedReplayer(config, params=Params(patrol_interval="5m"))
    for sym in symbols:
        base._ensure_klines(sym, "5m", rs, re)
        base._ensure_klines(sym, "1h", rs, re)
        base._ensure_klines(sym, "4h", rs, re)
    cached = base._klines
    base.close()

    done = 0
    for p in candidates:
        done += 1
        replayer = OptimizedReplayer(config, params=p)
        replayer._klines = cached
        replayer.initial = initial
        try:
            r = replayer.replay(alerts, name=p.name, range_start=rs, range_end=re)
        except Exception:
            replayer.close()
            continue
        ret = r.return_pct
        fills = r.buy_fills
        wins = sum(1 for t in r.closed if t.pnl_usdt > 0)
        replayer.close()

        if fills == 0:
            continue
        entry = (r.final, p, ret, fills, wins)
        if ret > 0:
            profitable.append(entry)
        best.append(entry)

        if done % 500 == 0:
            print(f"  ... {done}/{len(candidates)} 已测, 盈利方案 {len(profitable)}")

    best.sort(key=lambda x: x[2], reverse=True)
    profitable.sort(key=lambda x: x[2], reverse=True)

    print(f"\n完成: 有效 {len(best)} | 盈利 {len(profitable)}")
    print("\n=== TOP 15 (含亏损) ===")
    print(f"{'收益':>8} {'期末':>10} {'成交':>4} {'胜':>3} 参数")
    for final, p, ret, fills, wins in best[:15]:
        print(
            f"{ret:>+7.2f}% {final:>10.2f} {fills:>4} {wins:>3}  "
            f"TP{p.take_profit_pct:.0f} SL{p.stop_loss_pct:.0f} pos{p.position_pct*100:.0f}% "
            f"sc{p.min_score:.0f} {p.patrol_interval} 1h={p.require_1h_confirm} 4h={p.require_4h_confirm} "
            f"rep={p.repeat_alert_hours:.0f} sdr={p.same_day_no_rebuy} fao={p.first_alert_only} "
            f"dt={p.disable_trailing} lv={''.join(p.alert_levels)}"
        )

    if profitable:
        print("\n=== 盈利方案 TOP 10 ===")
        for final, p, ret, fills, wins in profitable[:10]:
            print(
                f"{ret:>+7.2f}% {final:>10.2f} {fills:>4} {wins:>3}  "
                f"TP{p.take_profit_pct:.0f} SL{p.stop_loss_pct:.0f} pos{p.position_pct*100:.0f}% "
                f"sc{p.min_score:.0f} {p.patrol_interval} 1h={p.require_1h_confirm} 4h={p.require_4h_confirm} "
                f"rep={p.repeat_alert_hours:.0f} sdr={p.same_day_no_rebuy} fao={p.first_alert_only} "
                f"dt={p.disable_trailing} lv={''.join(p.alert_levels)}"
            )
        top = profitable[0]
        print(f"\n>>> 最优盈利: {top[2]:+.2f}% | 期末 {top[0]:.2f} U | 成交 {top[3]}")
    else:
        print("\n>>> 全区间无盈利，尝试分段日...")

    # daily robustness for top profitable
    if profitable:
        top_p = profitable[0][1]
        print(f"\n=== 最优方案逐日验证 ===")
        day_wins = 0
        for d in ["2026-08-09", "2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13",
                  "2026-08-14", "2026-08-15", "2026-08-16", "2026-08-17", "2026-08-18"]:
            ddt = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            drs = ddt - timedelta(hours=30)
            dre = ddt + timedelta(days=1, hours=6)
            da = load_alerts_range("data/trades.db", d, d)
            if not da:
                continue
            rep = OptimizedReplayer(config, params=top_p)
            rep._klines = cached
            rep.initial = initial
            rr = rep.replay(da, name=d, range_start=drs, range_end=dre)
            rep.close()
            mark = "+" if rr.return_pct > 0 else ("=" if rr.return_pct == 0 else "-")
            if rr.return_pct > 0:
                day_wins += 1
            print(f"  {d} {rr.return_pct:>+6.2f}% fills={rr.buy_fills} [{mark}]")
        print(f"盈利日 {day_wins}/10")


if __name__ == "__main__":
    main()
