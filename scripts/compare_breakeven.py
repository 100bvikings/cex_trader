#!/usr/bin/env python3
"""Compare previous vs breakeven-tuned strategy on Aug 14-18."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from core.config import load_config
from scripts.hybrid_strategy_backtest import HybridStrategyReplayer, load_alerts_range, print_result
from scripts.optimize_strategy import OptimizedReplayer, Params

OLD_OVERLAY = {
    "aggressive_mode": {
        "trading": {
            "position_by_level": {"S": 0.08, "A": 0.05},
            "buy_triggers": {
                "confirm_1h_exempt_min_score": None,
            },
        },
        "sell_risk": {
            "take_profit_pct": 25,
            "trailing_stop_pct": 12,
            "min_trail_profit_pct": 12,
            "stop_loss_pct": 12,
        },
    },
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2026-08-14")
    parser.add_argument("--end", default="2026-08-18")
    parser.add_argument("--initial", type=float, default=1500.0)
    args = parser.parse_args()

    config = load_config()
    sd = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ed = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    rs, re = sd - timedelta(hours=30), ed + timedelta(days=1, hours=6)
    alerts = load_alerts_range("data/trades.db", args.start, args.end)
    symbols = sorted({a.symbol for a in alerts})

    print(f"对比回测 {args.start} ~ {args.end} | 告警 {len(alerts)} | 初始 {args.initial:.0f} U")
    print("新方案: TP12 / SL12 / 5%仓 / 关移动止盈 / score≥90豁免1h确认 / 防追+symbol冷却\n")

    scenarios = [
        ("旧方案 (TP25/移动止盈/S8%)", OLD_OVERLAY, False, "1h"),
        ("新方案 (TP12/无移动止盈/5%/1h豁免90)", None, False, "1h"),
        ("新方案 + 5m巡检", None, False, "5m"),
    ]

    results = []
    for name, overlay, tiered, patrol in scenarios:
        if overlay:
            rep = HybridStrategyReplayer(config, overlay=overlay, tiered_tp=tiered)
        else:
            rep = OptimizedReplayer(
                config,
                params=Params(
                    take_profit_pct=12,
                    stop_loss_pct=12,
                    position_pct=0.05,
                    min_score=58,
                    patrol_interval=patrol,
                    require_1h_confirm=True,
                    repeat_alert_hours=6,
                    same_day_no_rebuy=False,
                    disable_trailing=True,
                ),
            )
            # apply confirm_1h_exempt from config — OptimizedReplayer uses config overlay via Params
            rep.buy_triggers["confirm_1h_exempt_min_score"] = 90
        rep.initial = args.initial
        for sym in symbols:
            rep._ensure_klines(sym, "5m", rs, re)
            rep._ensure_klines(sym, patrol, rs, re)
        r = rep.replay(alerts, name=name, patrol_interval=patrol, range_start=rs, range_end=re)
        results.append(r)
        print_result(r)
        rep.close()

    old, new, new5m = results
    print("\n=== 汇总 ===")
    for r in results:
        tp = sum(1 for t in r.closed if t.exit_type == "SELL_TAKE_PROFIT")
        sl = sum(1 for t in r.closed if t.exit_type == "SELL_STOP_LOSS")
        print(f"{r.name}: {r.return_pct:+.2f}% | 期末 {r.final:.2f} U | 成交 {r.buy_fills} | 止盈 {tp} 止损 {sl}")
    print(f"\n新 vs 旧: {new.final - old.final:+.2f} U ({new.return_pct - old.return_pct:+.2f} pct)")
    print(f"5m巡检 vs 1h: {new5m.final - new.final:+.2f} U ({new5m.return_pct - new.return_pct:+.2f} pct)")


if __name__ == "__main__":
    main()
