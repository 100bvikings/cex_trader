#!/usr/bin/env python3
"""Per-alert PnL matrix → find profitable filter+exit combos."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from backtest.data_loader import load_candles
from binance.rest_client import BinanceRestClient
from core.config import load_config
from scripts.hybrid_strategy_backtest import load_alerts_range


@dataclass
class AlertOutcome:
    alert_id: int
    symbol: str
    level: str
    score: float
    alert_type: str
    entry_time: datetime
    entry_price: float
    matrix: dict[tuple[float, float], tuple[float, str]] = field(default_factory=dict)


def simulate_exit(candles, entry_time, entry_price, tp_pct, sl_pct, max_hours=72):
    deadline = entry_time + timedelta(hours=max_hours)
    for c in candles:
        ct = datetime.fromtimestamp(c.close_time / 1000, tz=timezone.utc)
        if ct <= entry_time:
            continue
        if ct > deadline:
            price = c.close
            return (price - entry_price) / entry_price * 100, "TIME"
        sl_price = entry_price * (1 - sl_pct / 100)
        if c.low <= sl_price:
            return -sl_pct, "SL"
        tp_price = entry_price * (1 + tp_pct / 100)
        if c.high >= tp_price:
            return tp_pct, "TP"
    if candles:
        price = candles[-1].close
        return (price - entry_price) / entry_price * 100, "END"
    return 0.0, "NONE"


def main():
    config = load_config()
    start, end = "2026-08-09", "2026-08-18"
    sd = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ed = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    rs, re = sd - timedelta(hours=6), ed + timedelta(days=1, hours=12)
    alerts = load_alerts_range("data/trades.db", start, end)
    print(f"告警 {len(alerts)} | 逐笔模拟 TP/SL", flush=True)

    rest = BinanceRestClient(
        config["binance"]["spot_base_url"],
        config["binance"]["futures_base_url"],
        config["binance"].get("request_delay", 0.05),
    )
    kcache: dict[str, list] = {}
    outcomes: list[AlertOutcome] = []
    tp_list = [3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25]
    sl_list = [4, 5, 6, 8, 10, 12, 15]

    for i, a in enumerate(alerts):
        if a.symbol not in kcache:
            kcache[a.symbol] = load_candles(rest, a.symbol, "1h", rs, re, market="spot")
        candles = kcache[a.symbol]
        matrix = {}
        for tp in tp_list:
            for sl in sl_list:
                matrix[(tp, sl)] = simulate_exit(candles, a.signal_time, a.price, tp, sl)
        outcomes.append(
            AlertOutcome(
                alert_id=a.id,
                symbol=a.symbol,
                level=a.alert_level,
                score=a.score,
                alert_type=a.alert_type,
                entry_time=a.signal_time,
                entry_price=a.price,
                matrix=matrix,
            )
        )
        if (i + 1) % 40 == 0:
            print(f"  {i+1}/{len(alerts)}", flush=True)

    rest.close()
    winnable = sum(1 for o in outcomes if any(v[0] > 0 for v in o.matrix.values()))
    print(f"完成 | 可盈利告警 {winnable}/{len(outcomes)}\n", flush=True)

    def portfolio_pnl(filt, tp, sl, pos_pct, initial=1500.0, max_open=4,
                      same_day_one=True, first_only=False, skip_h=0.0):
        balance = initial
        open_until: list[tuple[datetime, str, str]] = []  # exit_time, symbol, day
        trades = wins = 0
        seen_sym: set[str] = set()
        last_sym: dict[str, datetime] = {}

        for o in sorted([x for x in outcomes if filt(x)], key=lambda x: x.entry_time):
            t = o.entry_time
            day = t.date().isoformat()
            open_until = [(et, s, d) for et, s, d in open_until if et > t]
            if len(open_until) >= max_open:
                continue
            if any(s == o.symbol for _, s, _ in open_until):
                continue
            if same_day_one and any(s == o.symbol and d == day for _, s, d in open_until):
                continue
            if first_only and o.symbol in seen_sym:
                continue
            if skip_h > 0:
                prev = last_sym.get(o.symbol)
                if prev and (t - prev).total_seconds() / 3600 < skip_h:
                    continue

            pnl_pct, etype = o.matrix[(tp, sl)]
            cost = balance * pos_pct
            if cost < 40 or balance < cost:
                continue
            fee = cost * 0.002
            pnl_u = cost * pnl_pct / 100 - fee
            balance += pnl_u
            trades += 1
            if pnl_pct > 0:
                wins += 1
            seen_sym.add(o.symbol)
            last_sym[o.symbol] = t
            hold = 6 if etype == "TP" else (48 if etype == "SL" else 24)
            open_until.append((t + timedelta(hours=hold), o.symbol, day))

        ret = (balance - initial) / initial * 100
        return ret, trades, wins, balance

    filters = {
        "all": lambda o: True,
        "sc58": lambda o: o.score >= 58,
        "sc62": lambda o: o.score >= 62,
        "sc65": lambda o: o.score >= 65,
        "sc70": lambda o: o.score >= 70,
        "sc75": lambda o: o.score >= 75,
        "sc80": lambda o: o.score >= 80,
        "A": lambda o: o.level == "A",
        "Asc65": lambda o: o.level == "A" and o.score >= 65,
        "Asc70": lambda o: o.level == "A" and o.score >= 70,
        "Asc75": lambda o: o.level == "A" and o.score >= 75,
        "PUMP": lambda o: o.alert_type == "PUMP_SPOT",
        "Psc65": lambda o: o.alert_type == "PUMP_SPOT" and o.score >= 65,
        "Psc70": lambda o: o.alert_type == "PUMP_SPOT" and o.score >= 70,
        "Psc75": lambda o: o.alert_type == "PUMP_SPOT" and o.score >= 75,
        "RES": lambda o: o.alert_type == "RESONANCE",
        "RESsc70": lambda o: o.alert_type == "RESONANCE" and o.score >= 70,
        "noB": lambda o: o.level != "B",
    }

    profitable = []
    best = (-999.0, None)
    for fname, filt in filters.items():
        for tp, sl, pos in itertools.product(tp_list, sl_list, [0.03, 0.05, 0.08, 0.10, 0.12]):
            for sd, fo, sh in itertools.product([True, False], [True, False], [0, 6, 12, 24]):
                ret, trades, wins, final = portfolio_pnl(
                    filt, tp, sl, pos, same_day_one=sd, first_only=fo, skip_h=sh
                )
                if trades == 0:
                    continue
                cfg = dict(filter=fname, tp=tp, sl=sl, pos=pos, sd=sd, fo=fo, sh=sh,
                           trades=trades, wins=wins, final=final)
                if ret > 0:
                    profitable.append((ret, cfg))
                if ret > best[0]:
                    best = (ret, cfg)

    profitable.sort(key=lambda x: x[0], reverse=True)
    print(f"盈利组合 {len(profitable)}", flush=True)
    for ret, c in profitable[:25]:
        wr = c["wins"] / c["trades"] * 100
        print(
            f"{ret:>+6.2f}% -> {c['final']:.2f}U n={c['trades']} wr={wr:.0f}% | "
            f"{c['filter']} TP{c['tp']} SL{c['sl']} pos{c['pos']*100:.0f}% "
            f"sday={c['sd']} 1st={c['fo']} skip{c['sh']}h",
            flush=True,
        )

    if not profitable:
        print(f"\n无盈利。最接近: {best[0]:+.2f}% {best[1]}", flush=True)
        return

    ret, c = profitable[0]
    filt_fn = filters[c["filter"]]
    print(f"\n{'='*60}", flush=True)
    print(f">>> 最优: {ret:+.2f}% | 1500 -> {c['final']:.2f} U | {c['trades']}笔", flush=True)
    print(
        f"    filter={c['filter']} TP={c['tp']}% SL={c['sl']}% pos={c['pos']*100:.0f}% "
        f"same_day={c['sd']} first_only={c['fo']} skip={c['sh']}h",
        flush=True,
    )
    print("\n交易明细:", flush=True)
    for o in sorted([x for x in outcomes if filt_fn(x)], key=lambda x: x.entry_time):
        pnl, et = o.matrix[(c["tp"], c["sl"])]
        m = "+" if pnl > 0 else "-"
        print(
            f"  [{m}] {o.symbol:12} {o.entry_time.strftime('%m-%d %H:%M')} "
            f"sc={o.score:.0f} {o.level:1} {o.alert_type[:8]:8} -> {pnl:+.1f}% {et}",
            flush=True,
        )


if __name__ == "__main__":
    main()
