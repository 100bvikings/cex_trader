"""模拟盘资产：现金 + 持仓按市价折算 USDT。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from binance.rest_client import BinanceRestClient
from core.timezone_util import (
    shanghai_month_label,
    shanghai_month_start_utc_iso,
)
from trading.fees import spot_fee_rate, unrealized_pnl


def _snapshot_prices(conn: sqlite3.Connection, symbols: list[str]) -> dict[str, float]:
    prices: dict[str, float] = {}
    for symbol in symbols:
        row = conn.execute(
            "SELECT price FROM market_snapshots WHERE symbol=? AND market='spot' LIMIT 1",
            (symbol,),
        ).fetchone()
        if row:
            prices[symbol] = float(row["price"])
    return prices


def resolve_mark_prices(
    conn: sqlite3.Connection,
    symbols: list[str],
    rest: BinanceRestClient | None,
    fallbacks: dict[str, float],
) -> dict[str, float]:
    prices = _snapshot_prices(conn, symbols)
    missing = [s for s in symbols if s not in prices]
    if missing and rest:
        for symbol, price in rest.get_spot_prices(missing).items():
            prices[symbol] = price
    for symbol in symbols:
        if symbol not in prices and symbol in fallbacks:
            prices[symbol] = fallbacks[symbol]
    return prices


def build_portfolio(
    conn: sqlite3.Connection,
    *,
    rest: BinanceRestClient | None = None,
    run_id: str = "live",
    initial_balance: float = 100_000.0,
    fee_rate: float | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """模拟盘资产：现金 + 持仓按市价折算 USDT。"""
    if fee_rate is None:
        fee_rate = spot_fee_rate(config or {})

    bal_row = conn.execute(
        """SELECT balance_usdt FROM account_snapshots
           WHERE run_id=? ORDER BY id DESC LIMIT 1""",
        (run_id,),
    ).fetchone()
    cash = float(bal_row["balance_usdt"]) if bal_row else initial_balance

    rows = conn.execute(
        "SELECT * FROM positions WHERE status='open' AND run_id=?",
        (run_id,),
    ).fetchall()
    positions = [dict(r) for r in rows]

    fallbacks = {p["symbol"]: float(p["entry_price"]) for p in positions}
    symbols = sorted({p["symbol"] for p in positions})
    mark_prices = resolve_mark_prices(conn, symbols, rest, fallbacks)

    by_symbol: dict[str, dict[str, float]] = {}
    for pos in positions:
        sym = pos["symbol"]
        bucket = by_symbol.setdefault(
            sym,
            {"quantity": 0.0, "entry_cost_usdt": 0.0, "entry_price": float(pos["entry_price"])},
        )
        bucket["quantity"] += float(pos["quantity"])
        bucket["entry_cost_usdt"] += float(pos["entry_cost_usdt"])

    coin_holdings: list[dict[str, Any]] = []
    positions_value = 0.0
    for sym, agg in by_symbol.items():
        price = mark_prices.get(sym, agg["entry_price"])
        quantity = agg["quantity"]
        value = quantity * price
        entry_cost = agg["entry_cost_usdt"]
        pnl_usdt, pnl_pct = unrealized_pnl(entry_cost, quantity, price, fee_rate)
        positions_value += value
        coin_holdings.append(
            {
                "symbol": sym,
                "quantity": quantity,
                "price": price,
                "value_usdt": round(value, 2),
                "entry_cost_usdt": round(entry_cost, 2),
                "pnl_usdt": round(pnl_usdt, 2),
                "pnl_pct": round(pnl_pct, 2),
            }
        )

    coin_holdings.sort(key=lambda h: h["value_usdt"], reverse=True)

    total = cash + positions_value
    holdings: list[dict[str, Any]] = []
    if cash > 0:
        holdings.append(
            {
                "symbol": "USDT",
                "quantity": round(cash, 2),
                "price": 1.0,
                "value_usdt": round(cash, 2),
                "entry_cost_usdt": round(cash, 2),
                "pnl_usdt": 0.0,
                "pnl_pct": 0.0,
                "weight_pct": round(cash / total * 100, 1) if total else 100.0,
            }
        )
    for item in coin_holdings:
        item["weight_pct"] = round(item["value_usdt"] / total * 100, 1) if total else 0.0
        holdings.append(item)

    return {
        "cash_usdt": round(cash, 2),
        "positions_value_usdt": round(positions_value, 2),
        "total_usdt": round(total, 2),
        "open_positions": len(positions),
        "holdings": holdings,
    }


def _open_positions_at(
    trades: list[sqlite3.Row],
    as_of: str,
) -> dict[int, dict[str, float]]:
    """截至 as_of 时刻仍持有的仓位（position_id -> quantity/entry_price）。"""
    open_pos: dict[int, dict[str, float]] = {}
    for t in trades:
        if t["signal_time"] > as_of:
            break
        pid = t["position_id"]
        if pid is None:
            continue
        if t["side"] == "buy":
            open_pos[int(pid)] = {
                "quantity": float(t["quantity"]),
                "entry_price": float(t["price"]),
            }
        elif t["side"] == "sell":
            open_pos.pop(int(pid), None)
    return open_pos


def build_balance_curve(
    conn: sqlite3.Connection,
    *,
    rest: BinanceRestClient | None = None,
    run_id: str = "live",
    limit: int = 500,
    initial_balance: float = 100_000.0,
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """资金曲线：每个快照点的总资产 = 现金 + 当时持仓按成本价市值；末尾追加实时市价。"""
    snapshots = conn.execute(
        """SELECT timestamp, balance_usdt, event FROM account_snapshots
           WHERE run_id=? ORDER BY id ASC""",
        (run_id,),
    ).fetchall()
    if limit and len(snapshots) > limit:
        snapshots = snapshots[-limit:]

    trades = conn.execute(
        """SELECT side, price, quantity, position_id, signal_time
           FROM trade_records
           WHERE mode='paper' AND run_id=?
           ORDER BY signal_time ASC, id ASC""",
        (run_id,),
    ).fetchall()

    curve: list[dict[str, Any]] = []
    for snap in snapshots:
        ts = snap["timestamp"]
        cash = float(snap["balance_usdt"])
        open_pos = _open_positions_at(trades, ts)
        positions_value = sum(p["quantity"] * p["entry_price"] for p in open_pos.values())
        equity = cash + positions_value
        curve.append(
            {
                "timestamp": ts,
                "balance": round(equity, 2),
                "cash_usdt": round(cash, 2),
                "positions_value_usdt": round(positions_value, 2),
                "event": snap["event"],
            }
        )

    portfolio = build_portfolio(
        conn, rest=rest, run_id=run_id, initial_balance=initial_balance, config=config
    )
    live_point = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "balance": portfolio["total_usdt"],
        "cash_usdt": portfolio["cash_usdt"],
        "positions_value_usdt": portfolio["positions_value_usdt"],
        "event": "mark",
    }
    if curve and curve[-1]["event"] == "mark":
        curve[-1] = live_point
    else:
        curve.append(live_point)

    return curve


def month_start_iso() -> str:
    return shanghai_month_start_utc_iso()


def month_start_equity(
    curve: list[dict[str, Any]],
    month_start: str,
    initial_balance: float,
) -> float:
    """月初基准资产：上月末最后一点，或本月首个快照，或初始资金。"""
    last_before: float | None = None
    first_in_month: float | None = None
    for pt in curve:
        ts = pt["timestamp"]
        bal = float(pt["balance"])
        if ts < month_start:
            last_before = bal
        elif first_in_month is None:
            first_in_month = bal
    if last_before is not None:
        return last_before
    if first_in_month is not None:
        return first_in_month
    return initial_balance


def build_month_stats(
    conn: sqlite3.Connection,
    *,
    current_total: float,
    run_id: str = "live",
    initial_balance: float = 100_000.0,
    rest: BinanceRestClient | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    start = month_start_iso()

    row = conn.execute(
        """SELECT COUNT(*) as n, AVG(pnl_pct) as avg_pnl,
                  SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) as wins
           FROM trade_records
           WHERE mode='paper' AND side='sell' AND signal_time >= ?""",
        (start,),
    ).fetchone()
    closed = int(row["n"] or 0)
    wins = int(row["wins"] or 0)

    curve = build_balance_curve(
        conn,
        rest=rest,
        run_id=run_id,
        limit=2000,
        initial_balance=initial_balance,
        config=config,
    )
    start_equity = month_start_equity(curve, start, initial_balance)
    sql = """SELECT COALESCE(SUM(delta_usdt), 0) AS total
             FROM account_snapshots
             WHERE run_id=? AND event IN ('deposit', 'withdraw')"""
    params: list[Any] = [run_id]
    if start:
        sql += " AND timestamp >= ?"
        params.append(start)
    month_cash_adj = float(conn.execute(sql, params).fetchone()["total"] or 0)
    month_trading_delta = current_total - start_equity - month_cash_adj
    month_pnl_pct = (month_trading_delta / start_equity * 100) if start_equity > 0 else 0.0

    return {
        "label": shanghai_month_label(),
        "start_equity": round(start_equity, 2),
        "month_cash_adjustments": round(month_cash_adj, 2),
        "closed_trades": closed,
        "closed_wins": wins if closed else None,
        "win_rate": round(wins / closed * 100, 1) if closed else None,
        "avg_pnl_pct": round(float(row["avg_pnl"]), 2) if closed and row["avg_pnl"] is not None else None,
        "pnl_pct": round(month_pnl_pct, 2),
        "targets": [
            {"id": "conservative", "label": "保守", "pct": 8},
            {"id": "reasonable", "label": "合理", "pct": 12},
            {"id": "aggressive", "label": "激进", "pct": 20},
        ],
    }
