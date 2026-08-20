#!/usr/bin/env python3
"""Compare take-profit strategies on historical alert replay."""

from __future__ import annotations

import argparse
import copy
import sqlite3
from datetime import datetime, timedelta, timezone

from core.aggressive import apply_aggressive_mode
from core.config import load_config
from scripts.alert_day_replay import AlertDayReplayer, AlertRow, print_result


class StrategyReplayer(AlertDayReplayer):
    def __init__(
        self,
        config: dict,
        *,
        take_profit_pct: float = 12.0,
        stop_loss_pct: float = 12.0,
        same_day_no_rebuy: bool = False,
        disable_trailing: bool = True,
        aggressive: bool = True,
    ) -> None:
        cfg = copy.deepcopy(config)
        if aggressive:
            cfg = apply_aggressive_mode(
                {**cfg, "aggressive_mode": {**cfg.get("aggressive_mode", {}), "enabled": True}}
            )
        super().__init__(cfg, aggressive=aggressive)
        self.take_profit_pct = take_profit_pct
        self.stop_loss_pct = stop_loss_pct
        self.same_day_no_rebuy = same_day_no_rebuy
        self.sell_detector.risk["take_profit_pct"] = take_profit_pct
        self.sell_detector.risk["stop_loss_pct"] = stop_loss_pct
        if disable_trailing:
            self.sell_detector.risk["trailing_stop_pct"] = 999
            self.sell_detector.risk["min_trail_profit_pct"] = 999
        self._closed_symbol_days: set[tuple[str, str]] = set()

    def _can_buy(self, alert: AlertRow, balance: float, positions: list) -> bool:
        if self.same_day_no_rebuy:
            day = alert.signal_time.date().isoformat()
            if (alert.symbol, day) in self._closed_symbol_days:
                return False
        return super()._can_buy(alert, balance, positions)

    def _eval_sells(self, **kwargs):
        balance, positions = super()._eval_sells(**kwargs)
        if self.same_day_no_rebuy:
            closed = kwargs.get("closed")
            if closed:
                for t in closed:
                    if t.exit_type != "MARK_END":
                        day = t.exit_time.date().isoformat()
                        self._closed_symbol_days.add((t.symbol, day))
        return balance, positions

    def replay(self, alerts, **kwargs):
        self._closed_symbol_days.clear()
        return super().replay(alerts, **kwargs)


def load_alerts_range(db_path: str, start_day: str, end_day: str) -> list[AlertRow]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, price, signal_time
           FROM alert_log
           WHERE date(signal_time) >= ? AND date(signal_time) <= ?
           ORDER BY signal_time ASC, id ASC""",
        (start_day, end_day),
    ).fetchall()
    conn.close()
    out: list[AlertRow] = []
    for r in rows:
        if str(r["alert_type"]).startswith("SELL_"):
            continue
        out.append(
            AlertRow(
                id=int(r["id"]),
                symbol=r["symbol"],
                alert_type=r["alert_type"],
                alert_level=r["alert_level"],
                score=float(r["score"] or 0),
                price=float(r["price"] or 0),
                signal_time=datetime.fromisoformat(r["signal_time"]),
            )
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2026-08-14")
    parser.add_argument("--end", default="2026-08-18")
    parser.add_argument("--db", default="data/trades.db")
    parser.add_argument("--initial", type=float, default=1500.0)
    args = parser.parse_args()

    config = load_config()
    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    range_start = start - timedelta(hours=30)
    range_end = end + timedelta(days=1, hours=6)

    alerts = load_alerts_range(args.db, args.start, args.end)
    symbols = sorted({a.symbol for a in alerts})

    print(f"回测区间 {args.start} ~ {args.end} (UTC)")
    print(f"买入类告警 {len(alerts)} 条 | 币种 {len(symbols)} | 初始资金 {args.initial:.0f} U")
    print("巡检: 1h K 线（接近实盘）| 买入: 当前 aggressive 规则\n")

    scenarios = [
        ("当前策略 (TP 12% / SL 12% / 移动止盈开)", 12, 12, False),
        ("4% 固定止盈 (SL 12%)", 4, 12, False),
        ("4% 止盈 + 当日同币不二次买入", 4, 12, True),
    ]

    results = []
    for name, tp, sl, no_rebuy in scenarios:
        replayer = StrategyReplayer(
            config,
            take_profit_pct=tp,
            stop_loss_pct=sl,
            same_day_no_rebuy=no_rebuy,
        )
        replayer.initial = args.initial
        print(f"预拉 K 线 ({name})...")
        for sym in symbols:
            replayer._ensure_klines(sym, "5m", range_start, range_end)
            replayer._ensure_klines(sym, "1h", range_start, range_end)
        r = replayer.replay(
            alerts,
            name=name,
            patrol_interval="1h",
            require_tf_confirm=None,
            range_start=range_start,
            range_end=range_end,
        )
        results.append(r)
        print_result(r)
        replayer.close()

    print("\n=== 汇总对比 ===")
    print(f"{'策略':<36} {'期末(U)':>10} {'收益':>8} {'胜率':>8} {'成交':>6} {'止盈笔':>6} {'止损笔':>6}")
    for r in results:
        tp_n = sum(1 for t in r.closed if t.exit_type == "SELL_TAKE_PROFIT")
        sl_n = sum(1 for t in r.closed if t.exit_type == "SELL_STOP_LOSS")
        wr = r.win_rate
        wr_s = f"{wr:.0f}%" if wr is not None else "—"
        print(
            f"{r.name:<36} {r.final:>10.2f} {r.return_pct:>+7.2f}% {wr_s:>8} "
            f"{r.buy_fills:>6} {tp_n:>6} {sl_n:>6}"
        )

    best = max(results, key=lambda x: x.final)
    print(f"\n最优: {best.name} → {best.final:.2f} U ({best.return_pct:+.2f}%)")
    cur = results[0]
    tp4 = results[2]
    diff = tp4.final - cur.final
    print(f"4%+不二次买 vs 当前: {diff:+.2f} U ({tp4.return_pct - cur.return_pct:+.2f} pct)")
    if tp4.final > args.initial:
        print("结论: 4% 止盈 + 当日不二次买 在该区间可扭亏为盈")
    elif tp4.final > cur.final:
        print("结论: 4% 策略优于当前，但整体仍未扭亏")
    else:
        print("结论: 4% 策略未能优于当前或未扭亏")


if __name__ == "__main__":
    main()
