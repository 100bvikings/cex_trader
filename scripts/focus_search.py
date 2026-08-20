#!/usr/bin/env python3
"""Final focused search — preload once, hunt profitable full replay."""

from __future__ import annotations

import itertools
import sys
from datetime import datetime, timedelta, timezone

from core.config import load_config
from scripts.hybrid_strategy_backtest import load_alerts_range
from scripts.optimize_strategy import OptimizedReplayer, Params


def main():
    sys.stdout.reconfigure(line_buffering=True)
    config = load_config()
    ranges = [
        ("2026-08-09", "2026-08-18", "全段"),
        ("2026-08-09", "2026-08-13", "前段"),
        ("2026-08-14", "2026-08-18", "后段"),
    ]

    # hand-picked around best losers + scan hints
    grid: list[Params] = []
    for tp, sl, pos, ms, patrol, c1h, c4h, rep, sdr, fao, dt, mx in itertools.product(
        [8, 10, 12, 15, 18],
        [6, 8, 10, 12],
        [0.03, 0.05, 0.08],
        [58, 62, 65, 68, 70, 75],
        ["5m", "1h"],
        [False, True],
        [False, True],
        [0, 6],
        [True, False],
        [True, False],
        [True, False],
        [2, 4],
    ):
        if c1h and c4h:
            continue
        if c4h and patrol == "5m":
            continue
        if tp < sl * 0.5 and sl >= 10:
            continue
        grid.append(
            Params(
                take_profit_pct=tp,
                stop_loss_pct=sl,
                position_pct=pos,
                min_score=ms,
                patrol_interval=patrol,
                require_1h_confirm=c1h,
                require_4h_confirm=c4h,
                repeat_alert_hours=rep,
                same_day_no_rebuy=sdr,
                first_alert_only=fao,
                disable_trailing=dt,
                max_open=mx,
            )
        )

    print(f"聚焦搜索 {len(grid)} 组", flush=True)

    for start, end, label in ranges:
        sd = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        ed = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        rs, re = sd - timedelta(hours=30), ed + timedelta(days=1, hours=6)
        alerts = load_alerts_range("data/trades.db", start, end)
        syms = sorted({a.symbol for a in alerts})
        base = OptimizedReplayer(config, params=Params())
        for s in syms:
            base._ensure_klines(s, "5m", rs, re)
            base._ensure_klines(s, "1h", rs, re)
        kl = base._klines
        base.close()

        profitable = []
        best = (-999.0, None)
        for i, p in enumerate(grid):
            r = OptimizedReplayer(config, params=p)
            r._klines = kl
            r.initial = 1500.0
            res = r.replay(alerts, name="", range_start=rs, range_end=re)
            r.close()
            if res.buy_fills == 0:
                continue
            if res.return_pct > 0:
                profitable.append((res.return_pct, res.final, res.buy_fills, res.win_rate, p, res))
            if res.return_pct > best[0]:
                best = (res.return_pct, (res.final, res.buy_fills, p, res))

        profitable.sort(key=lambda x: x[0], reverse=True)
        print(f"\n[{label}] {start}~{end} alerts={len(alerts)} | 盈利 {len(profitable)} | best {best[0]:+.2f}%", flush=True)
        for ret, final, n, wr, p, res in profitable[:5]:
            wrs = f"{wr:.0f}%" if wr is not None else "-"
            print(
                f"  {ret:+.2f}% {final:.2f}U n={n} wr={wrs} "
                f"TP{p.take_profit_pct} SL{p.stop_loss_pct} pos{p.position_pct*100:.0f}% "
                f"sc{p.min_score} {p.patrol_interval} 1h={p.require_1h_confirm} 4h={p.require_4h_confirm} "
                f"rep={p.repeat_alert_hours} sdr={p.same_day_no_rebuy} fao={p.first_alert_only} dt={p.disable_trailing}",
                flush=True,
            )
        if profitable:
            ret, final, n, wr, p, res = profitable[0]
            print("  明细:", flush=True)
            for t in res.closed:
                if t.exit_type != "MARK_END":
                    print(f"    {t.symbol} {t.pnl_pct:+.1f}% ({t.pnl_usdt:+.2f}U) [{t.exit_type}]", flush=True)
        elif best[1]:
            final, n, p, res = best[1]
            print(
                f"  无盈利。最接近 {best[0]:+.2f}% n={n} "
                f"TP{p.take_profit_pct} SL{p.stop_loss_pct} sc{p.min_score} {p.patrol_interval}",
                flush=True,
            )


if __name__ == "__main__":
    main()
