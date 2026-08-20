#!/usr/bin/env python3
"""Compare baseline vs naive rolling vs conditional rolling rotation."""

from __future__ import annotations

import argparse
import sqlite3
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Literal

from core.aggressive import apply_aggressive_mode
from core.config import load_config
from core.stale_position import (
    load_stale_cleanup_config,
    position_hold_hours,
    select_stale_closures,
    shanghai_cleanup_moments,
)
from scripts.alert_day_replay import AlertDayReplayer, ClosedTrade, Position
from trading.fees import buy_fill, realized_pnl, sell_fill
from trading.paper import PaperTradingExecutor

RotateMode = Literal["none", "naive", "conditional"]


def price_at(replayer: AlertDayReplayer, symbol: str, ts: datetime, range_start: datetime) -> float:
    patrol = replayer.config.get("runtime", {}).get("position_patrol_kline_interval", "1h")
    candles = replayer._candles_up_to(symbol, patrol, ts, range_start)
    return candles[-1].close if candles else 0.0


def mark_equity(
    replayer: AlertDayReplayer,
    cash: float,
    positions: list[Position],
    ts: datetime,
    range_start: datetime,
) -> float:
    return cash + sum(
        p.quantity * (price_at(replayer, p.symbol, ts, range_start) or p.entry_price) for p in positions
    )


def force_close(
    replayer: AlertDayReplayer,
    pos: Position,
    ts: datetime,
    range_start: datetime,
    exit_type: str,
) -> tuple[float, ClosedTrade]:
    px = price_at(replayer, pos.symbol, ts, range_start) or pos.entry_price
    _, net, _ = sell_fill(pos.quantity, px, replayer.fee_rate)
    pnl_u, pnl_p = realized_pnl(pos.entry_cost, net)
    return net, ClosedTrade(
        pos.symbol, pos.entry_time, ts, pos.entry_price, px, pnl_u, pnl_p, exit_type, pos.alert_id
    )


def pick_evict(replayer: AlertDayReplayer, positions: list[Position], ts: datetime, range_start: datetime):
    worst_i, worst_pnl = None, float("inf")
    for i, p in enumerate(positions):
        px = price_at(replayer, p.symbol, ts, range_start) or p.entry_price
        pnl = (px / p.entry_price - 1) * 100
        if pnl < worst_pnl:
            worst_pnl, worst_i = pnl, i
    return worst_i, worst_pnl


def entry_score(pos: Position) -> float:
    return float(pos.entry_score or 0.0)


def conditional_rotate_ok(
    evict_pnl: float,
    evict_score: float,
    new_score: float,
    *,
    max_pnl_pct: float,
    min_score_delta: float,
) -> tuple[bool, str]:
    if evict_pnl > max_pnl_pct:
        return False, f"worst {evict_pnl:+.1f}% > {max_pnl_pct}%"
    if new_score < evict_score + min_score_delta:
        return False, f"score +{new_score - evict_score:.0f} < {min_score_delta:.0f} (old {evict_score:.0f}→new {new_score:.0f})"
    return True, ""


def apply_stale_cleanup(
    replayer: AlertDayReplayer,
    *,
    positions: list[Position],
    balance: float,
    closed: list[ClosedTrade],
    ts: datetime,
    range_start: datetime,
    last_check: dict[str, datetime],
    patrol_interval: str,
    stale_cfg,
) -> tuple[float, list[Position], list[str]]:
    """Run patrol sells up to ts, then midnight stale slot cleanup."""
    balance, positions = replayer._eval_sells(
        positions=positions,
        balance=balance,
        closed=closed,
        until=ts,
        last_check=last_check,
        range_start=range_start,
        patrol_interval=patrol_interval,
    )
    if len(positions) < stale_cfg.trigger_min_open:
        return balance, positions, []

    items: list[tuple[Position, float, float, float]] = []
    for pos in positions:
        px = price_at(replayer, pos.symbol, ts, range_start) or pos.entry_price
        pnl = (px / pos.entry_price - 1) * 100
        hold_h = position_hold_hours(pos.entry_time, ts)
        metrics = replayer._metrics_at(pos.symbol, ts, range_start)
        chg_4h = float(metrics.change_4h_pct) if metrics else 0.0
        items.append((pos, pnl, hold_h, chg_4h))

    to_close = select_stale_closures(items, stale_cfg)
    log: list[str] = []
    for pos, reason in to_close:
        net, trade = force_close(replayer, pos, ts, range_start, "STALE_CLEANUP")
        balance += net
        closed.append(trade)
        positions.remove(pos)
        log.append(
            f"STALE {pos.symbol}({trade.pnl_pct:+.1f}%) @{ts.astimezone().strftime('%m-%d %H:%M')} — {reason}"
        )
    return balance, positions, log


def replay_mode(
    *,
    rotate_mode: RotateMode,
    day: datetime,
    range_start: datetime,
    range_end: datetime,
    start_cash: float,
    start_positions: list[Position],
    config: dict,
    db_path: str,
    rotate_max_pnl_pct: float = -8.0,
    rotate_min_score_delta: float = 20.0,
    stale_cleanup: bool = False,
) -> dict:
    patrol = config.get("runtime", {}).get("position_patrol_kline_interval", "1h")
    require_1h = bool(config.get("trading", {}).get("buy_triggers", {}).get("require_1h_confirm", False))
    paper = config.get("trading", {}).get("paper", {})
    trading = config.get("trading", {})
    max_open = PaperTradingExecutor._resolve_max_open(paper, trading)

    r = AlertDayReplayer(config, aggressive=False)
    r.max_open = max_open
    balance = start_cash
    positions = deepcopy(start_positions)
    closed: list[ClosedTrade] = []
    skipped: list[str] = []
    last_check = {p.symbol: p.entry_time for p in positions}
    buy_fills = rotations = rotate_denied = stale_closes = 0
    stale_logs: list[str] = []
    buy_types = set(r.buy_triggers.get("alert_types", ["PUMP_SPOT", "RESONANCE", "LISTING_LIVE"]))
    stale_cfg = load_stale_cleanup_config(config) if stale_cleanup else None
    cleanup_times: list[datetime] = []
    cleanup_idx = 0
    if stale_cfg and stale_cfg.enabled:
        cleanup_times = shanghai_cleanup_moments(range_start, range_end, stale_cfg)

    buy_alerts = [
        a
        for a in r.load_alerts(db_path, day.strftime("%Y-%m-%d"))
        if a.alert_type in buy_types
    ]

    for alert in buy_alerts:
        while stale_cleanup and cleanup_idx < len(cleanup_times) and cleanup_times[cleanup_idx] <= alert.signal_time:
            ts = cleanup_times[cleanup_idx]
            balance, positions, logs = apply_stale_cleanup(
                r,
                positions=positions,
                balance=balance,
                closed=closed,
                ts=ts,
                range_start=range_start,
                last_check=last_check,
                patrol_interval=patrol,
                stale_cfg=stale_cfg,
            )
            stale_closes += len(logs)
            stale_logs.extend(logs)
            cleanup_idx += 1

        balance, positions = r._eval_sells(
            positions=positions,
            balance=balance,
            closed=closed,
            until=alert.signal_time,
            last_check=last_check,
            range_start=range_start,
            patrol_interval=patrol,
        )
        if alert.alert_level not in r.buy_triggers.get("alert_levels", ["S", "A"]):
            continue
        if alert.score < r.buy_triggers.get("min_score", 58):
            continue
        if require_1h and not r._passes_tf_confirm(alert.symbol, alert.signal_time, range_start, "1h"):
            skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (no 1h confirm)")
            continue
        if sum(1 for p in positions if p.symbol == alert.symbol) >= r.max_per_symbol:
            skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (already held)")
            continue

        if len(positions) >= max_open:
            if rotate_mode == "none":
                skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (full {max_open})")
                continue
            evict_i, evict_pnl = pick_evict(r, positions, alert.signal_time, range_start)
            if evict_i is None:
                skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (rotate failed)")
                continue
            evicted = positions[evict_i]
            evict_sc = entry_score(evicted)
            if rotate_mode == "conditional":
                ok, reason = conditional_rotate_ok(
                    evict_pnl,
                    evict_sc,
                    alert.score,
                    max_pnl_pct=rotate_max_pnl_pct,
                    min_score_delta=rotate_min_score_delta,
                )
                if not ok:
                    rotate_denied += 1
                    skipped.append(
                        f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} "
                        f"(full, no rotate: {evicted.symbol} {reason})"
                    )
                    continue
            evicted = positions.pop(evict_i)
            net, trade = force_close(r, evicted, alert.signal_time, range_start, "ROTATE_OUT")
            balance += net
            closed.append(trade)
            rotations += 1
            skipped.append(
                f"ROTATE {evicted.symbol}({evict_pnl:+.1f}% sc={entry_score(evicted):.0f}) -> "
                f"{alert.symbol} sc={alert.score:.0f} @{alert.signal_time.strftime('%H:%M')}"
            )

        if not r._can_buy(alert, balance, positions):
            skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (rules/cash)")
            continue
        cost = min(r._position_size(balance, alert.alert_level), balance)
        qty, _ = buy_fill(cost, alert.price, r.fee_rate)
        if qty <= 0:
            continue
        balance -= cost
        positions.append(
            Position(
                alert.symbol,
                alert.price,
                cost,
                qty,
                alert.price,
                alert.signal_time,
                alert.id,
                entry_score=alert.score,
            )
        )
        last_check[alert.symbol] = alert.signal_time
        buy_fills += 1

    while stale_cleanup and cleanup_idx < len(cleanup_times):
        ts = cleanup_times[cleanup_idx]
        balance, positions, logs = apply_stale_cleanup(
            r,
            positions=positions,
            balance=balance,
            closed=closed,
            ts=ts,
            range_start=range_start,
            last_check=last_check,
            patrol_interval=patrol,
            stale_cfg=stale_cfg,
        )
        stale_closes += len(logs)
        stale_logs.extend(logs)
        cleanup_idx += 1

    balance, positions = r._eval_sells(
        positions=positions,
        balance=balance,
        closed=closed,
        until=range_end,
        last_check=last_check,
        range_start=range_start,
        patrol_interval=patrol,
    )
    for pos in positions:
        net, trade = force_close(r, pos, range_end, range_start, "MARK_END")
        balance += net
        closed.append(trade)
    positions = []

    start_eq = mark_equity(r, start_cash, start_positions, day, range_start)
    final_eq = balance
    realized = sum(t.pnl_usdt for t in closed if t.exit_type not in ("MARK_END",))
    mark_only = sum(t.pnl_usdt for t in closed if t.exit_type == "MARK_END")
    normal = [t for t in closed if t.exit_type not in ("MARK_END", "ROTATE_OUT")]
    wins = [t for t in normal if t.pnl_usdt > 0]
    label = rotate_mode if not stale_cleanup else f"{rotate_mode}+stale"
    return {
        "mode": label,
        "start_eq": round(start_eq, 2),
        "final_eq": round(final_eq, 2),
        "return_pct": round((final_eq - start_eq) / start_eq * 100, 2) if start_eq else 0,
        "realized_pnl": round(realized, 2),
        "mark_pnl": round(mark_only, 2),
        "buy_fills": buy_fills,
        "rotations": rotations,
        "rotate_denied": rotate_denied,
        "stale_closes": stale_closes,
        "stale_logs": stale_logs,
        "closed": closed,
        "skipped": skipped,
        "wins": len(wins),
        "closed_n": len(normal),
    }


def load_entry_score(db_path: str, symbol: str, entry_time: datetime) -> float:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        """SELECT score FROM alert_log
           WHERE symbol=? AND alert_type IN ('PUMP_SPOT','RESONANCE','LISTING_LIVE')
           ORDER BY ABS(strftime('%s', signal_time) - ?) ASC LIMIT 1""",
        (symbol, int(entry_time.timestamp())),
    ).fetchone()
    conn.close()
    return float(row["score"]) if row and row["score"] is not None else 0.0


def make_start_positions(db_path: str) -> list[Position]:
    specs = [
        ("HEMIUSDT", 0.00922, 489.48, 0.00966, datetime(2026, 8, 19, 14, 46, 7, tzinfo=timezone.utc)),
        ("CRCLBUSDT", 79.24, 489.48, 85.91, datetime(2026, 8, 19, 14, 51, 26, tzinfo=timezone.utc)),
        ("ZECUSDT", 544.88, 486.40, 580.0, datetime(2026, 8, 19, 15, 6, 32, tzinfo=timezone.utc)),
    ]
    out: list[Position] = []
    for sym, ep, cost, peak, et in specs:
        sc = load_entry_score(db_path, sym, et)
        out.append(
            Position(sym, ep, cost, cost / ep, peak, et, 0, entry_score=sc)
        )
    return out


def print_result(r: dict, label: str) -> None:
    print(f"\n[{label}]")
    print(f"  Final: {r['final_eq']}U | Return: {r['return_pct']:+.2f}%")
    print(f"  Realized: {r['realized_pnl']:+.2f}U | Mark-to-market closes: {r['mark_pnl']:+.2f}U")
    print(
        f"  Buys: {r['buy_fills']} | Exits: {r['closed_n']} (wins {r['wins']}) | "
        f"Rotations: {r['rotations']} | Rotate denied: {r['rotate_denied']}"
    )
    if r.get("stale_closes"):
        print(f"  Stale cleanup closes: {r['stale_closes']}")
        for s in r.get("stale_logs", []):
            print(f"    {s}")
    missed = [s for s in r["skipped"] if "(full" in s]
    print(f"  Missed (full): {len(missed)}")
    rotates = [s for s in r["skipped"] if s.startswith("ROTATE")]
    if rotates:
        print("  Rotations:")
        for s in rotates:
            print(f"    {s}")
    denied = [s for s in r["skipped"] if "no rotate" in s]
    if denied:
        print("  Rotate denied:")
        for s in denied:
            print(f"    {s}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", default="2026-08-20")
    parser.add_argument("--end", default="2026-08-20T16:10:00+00:00")
    parser.add_argument("--rotate-max-pnl", type=float, default=-8.0, help="only rotate if worst PnL <= this")
    parser.add_argument("--rotate-min-score-delta", type=float, default=20.0)
    args = parser.parse_args()

    raw = load_config()
    config = apply_aggressive_mode(
        {**raw, "aggressive_mode": {**raw.get("aggressive_mode", {}), "enabled": True}}
    )

    day = datetime.strptime(args.day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    range_start = day - timedelta(hours=6)
    range_end = datetime.fromisoformat(args.end)
    db_path = config.get("analysis", {}).get("db_path", "data/trades.db")
    start_cash = 7776.26
    start_positions = make_start_positions(db_path)

    base = AlertDayReplayer(config, aggressive=False)
    alerts = base.load_alerts(db_path, args.day)
    patrol = config.get("runtime", {}).get("position_patrol_kline_interval", "1h")
    symbols = sorted({a.symbol for a in alerts} | {p.symbol for p in start_positions})
    print(f"Day {args.day} | symbols={len(symbols)} patrol={patrol} end={range_end.isoformat()}")
    print(
        f"Conditional rotate: worst PnL <= {args.rotate_max_pnl}% AND new_score >= old_score + {args.rotate_min_score_delta:.0f}"
    )
    for sym in symbols:
        base._ensure_klines(sym, "5m", range_start, range_end)
        base._ensure_klines(sym, patrol, range_start, range_end)

    common = dict(
        day=day,
        range_start=range_start,
        range_end=range_end,
        start_cash=start_cash,
        start_positions=start_positions,
        config=config,
        db_path=db_path,
        rotate_max_pnl_pct=args.rotate_max_pnl,
        rotate_min_score_delta=args.rotate_min_score_delta,
    )
    baseline = replay_mode(rotate_mode="none", stale_cleanup=False, **common)
    stale = replay_mode(rotate_mode="none", stale_cleanup=True, **common)
    naive = replay_mode(rotate_mode="naive", stale_cleanup=False, **common)
    conditional = replay_mode(rotate_mode="conditional", stale_cleanup=False, **common)
    base.close()

    stale_cfg = load_stale_cleanup_config(config)
    cleanup_times = shanghai_cleanup_moments(range_start, range_end, stale_cfg)
    print(f"Stale cleanup slots in range: {len(cleanup_times)}")
    for t in cleanup_times:
        print(f"  {t.isoformat()}")

    print("\n" + "=" * 72)
    print(f"Start equity ~{baseline['start_eq']}U")
    print_result(baseline, "Baseline (skip when full)")
    print_result(stale, "Baseline + stale cleanup @ 00:05")
    print_result(naive, "Naive rolling (evict worst PnL)")
    print_result(conditional, "Conditional rolling (loss + score gate)")

    print(f"\n>>> Stale vs baseline: {stale['final_eq'] - baseline['final_eq']:+.2f}U")
    print(f">>> Conditional vs baseline: {conditional['final_eq'] - baseline['final_eq']:+.2f}U")
    print(f">>> Naive vs baseline: {naive['final_eq'] - baseline['final_eq']:+.2f}U")
    print(f">>> Conditional vs naive: {conditional['final_eq'] - naive['final_eq']:+.2f}U")


if __name__ == "__main__":
    main()
