"""模拟盘资产：现金 + 持仓按市价折算 USDT。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from binance.rest_client import BinanceRestClient
from core.timezone_util import (
    shanghai_month_label,
    shanghai_month_start_utc_iso,
)
from trading.fees import spot_fee_rate, unrealized_pnl
from trading.futures_fees import unrealized_pnl_futures
from trading.mode_util import is_binance_demo, is_exchange_execution, trading_mode


def exchange_cash_overrides(
    monitor_ref: Any | None,
    config: dict[str, Any] | None = None,
) -> tuple[float | None, float | None]:
    """Demo/实盘时取交易所可用余额；否则 (None, None) 走本地快照。

    独立 api 进程没有 monitor_ref，会直连币安 Demo/实盘签名接口，
    避免「现货现金」一直停在启动时写入的本地种子余额。
    """
    cfg = config or getattr(monitor_ref, "config", None) or {}
    if not (is_binance_demo(cfg) or trading_mode(cfg) == "live"):
        return None, None
    if monitor_ref is not None and hasattr(monitor_ref, "exchange_wallets"):
        snap = monitor_ref.exchange_wallets()
        return float(snap.get("spot", 0)), float(snap.get("usdt_m", 0))
    if monitor_ref is not None:
        spot = None
        fut = None
        paper = getattr(monitor_ref, "paper", None)
        if paper is not None and hasattr(paper, "get_balance"):
            try:
                spot = float(paper.get_balance())
            except Exception:
                spot = None
        fut_ex = getattr(monitor_ref, "futures_paper", None) or getattr(
            monitor_ref, "live_futures", None
        )
        if fut_ex is not None and hasattr(fut_ex, "get_wallet_balance"):
            try:
                fut = float(fut_ex.get_wallet_balance())
            except Exception:
                fut = None
        if spot is not None or fut is not None:
            return spot, fut
    from trading.exchange_balances import fetch_exchange_wallets

    snap = fetch_exchange_wallets(cfg)
    if not snap:
        return None, None
    return float(snap.get("spot", 0)), float(snap.get("usdt_m", 0))


def paper_initial_balance(config: dict[str, Any] | None) -> float:
    return float(
        (config or {}).get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
    )


def exchange_equity_from_monitor(monitor_ref: Any | None) -> float | None:
    """现货全权益（含 USDC 等）+ 合约权益。"""
    if monitor_ref is None:
        return None
    cfg = getattr(monitor_ref, "config", None) if monitor_ref is not None else None
    from trading.exchange_balances import fetch_exchange_total_equity

    rest = getattr(monitor_ref, "rest", None)
    snap = fetch_exchange_total_equity(cfg, rest=rest)
    if snap and float(snap.get("equity") or 0) > 0:
        return float(snap["equity"])
    # 回退：仅 USDT free + 合约
    spot_ov, fut_ov = exchange_cash_overrides(monitor_ref, cfg)
    if spot_ov is None and fut_ov is None:
        return None
    spot = float(spot_ov or 0.0)
    fut = float(fut_ov or 0.0)
    fut_ex = getattr(monitor_ref, "live_futures", None) or getattr(
        monitor_ref, "futures_paper", None
    )
    if fut_ex is not None and hasattr(fut_ex, "get_wallet_equity"):
        try:
            equity = float(fut_ex.get_wallet_equity())
            if equity > 0:
                fut = equity
        except Exception:
            pass
    total = spot + fut
    return total if total > 0 else None


def resolve_equity_baseline(
    conn: sqlite3.Connection,
    *,
    config: dict[str, Any] | None = None,
    monitor_ref: Any | None = None,
    run_id: str = "live",
) -> float:
    """月初/总盈亏基准：交易所模式读模拟盘资金，否则用 paper.initial。"""
    paper_initial = paper_initial_balance(config)
    if not is_exchange_execution(config):
        return paper_initial

    # 1) 启动时写入的交易所基准
    row = conn.execute(
        "SELECT value_json FROM runtime_state WHERE key=?",
        ("exchange_baseline_equity",),
    ).fetchone()
    if row:
        try:
            payload = json.loads(row["value_json"])
            val = float(payload.get("equity") or 0)
            if val > 0:
                return val
        except Exception:
            pass

    # 2) 首次 exchange_sync 快照（现货+合约）
    spot_row = conn.execute(
        """SELECT balance_usdt FROM account_snapshots
           WHERE run_id=? AND COALESCE(wallet,'spot')='spot' AND event='exchange_sync'
           ORDER BY id ASC LIMIT 1""",
        (run_id,),
    ).fetchone()
    fut_row = conn.execute(
        """SELECT balance_usdt FROM account_snapshots
           WHERE run_id=? AND wallet='usdt_m' AND event='exchange_sync'
           ORDER BY id ASC LIMIT 1""",
        (run_id,),
    ).fetchone()
    synced = 0.0
    if spot_row:
        synced += float(spot_row["balance_usdt"] or 0)
    if fut_row:
        synced += float(fut_row["balance_usdt"] or 0)
    if synced > 0:
        return synced

    # 3) 实时读模拟盘
    live = exchange_equity_from_monitor(monitor_ref)
    if live is not None and live > 0:
        return live

    return paper_initial


def _snapshot_prices(
    conn: sqlite3.Connection, symbols: list[str], *, market: str = "spot"
) -> dict[str, float]:
    prices: dict[str, float] = {}
    for symbol in symbols:
        row = conn.execute(
            "SELECT price FROM market_snapshots WHERE symbol=? AND market=? AND exchange='binance' LIMIT 1",
            (symbol, market),
        ).fetchone()
        if row:
            prices[symbol] = float(row["price"])
    return prices


def resolve_mark_prices(
    conn: sqlite3.Connection,
    symbols: list[str],
    rest: BinanceRestClient | None,
    fallbacks: dict[str, float],
    *,
    market: str = "spot",
) -> dict[str, float]:
    prices = _snapshot_prices(conn, symbols, market=market)
    missing = [s for s in symbols if s not in prices]
    if missing and rest:
        if market == "usdt_m":
            for symbol, price in rest.get_futures_prices(missing).items():
                prices[symbol] = price
        else:
            for symbol, price in rest.get_spot_prices(missing).items():
                prices[symbol] = price
    for symbol in symbols:
        if symbol not in prices and symbol in fallbacks:
            prices[symbol] = fallbacks[symbol]
    return prices


def _wallet_balance(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    wallet: str,
    default: float = 0.0,
) -> float:
    row = conn.execute(
        """SELECT balance_usdt FROM account_snapshots
           WHERE run_id=? AND COALESCE(wallet, 'spot')=?
           ORDER BY id DESC LIMIT 1""",
        (run_id, wallet),
    ).fetchone()
    return float(row["balance_usdt"]) if row else default


def build_portfolio(
    conn: sqlite3.Connection,
    *,
    rest: BinanceRestClient | None = None,
    run_id: str = "live",
    initial_balance: float = 100_000.0,
    fee_rate: float | None = None,
    config: dict[str, Any] | None = None,
    spot_cash_override: float | None = None,
    futures_cash_override: float | None = None,
) -> dict[str, Any]:
    """资产：现货现金 + 现货持仓 + 合约钱包 + 合约未实现盈亏。

    币安 Demo/实盘：持仓与数量以交易所账户为准（不展示仅存在于本地的仓）。
    """
    if fee_rate is None:
        fee_rate = spot_fee_rate(config or {})

    if spot_cash_override is not None:
        spot_cash = float(spot_cash_override)
    else:
        spot_cash = _wallet_balance(conn, run_id=run_id, wallet="spot", default=initial_balance)
    if futures_cash_override is not None:
        futures_cash = float(futures_cash_override)
    else:
        futures_cash = _wallet_balance(conn, run_id=run_id, wallet="usdt_m", default=0.0)

    exchange_mode = is_exchange_execution(config)
    coin_holdings: list[dict[str, Any]] = []
    positions_value = 0.0
    futures_unrealized = 0.0
    futures_margin = 0.0
    open_spot_count = 0
    open_fut_count = 0

    if exchange_mode:
        from api.exchange_positions import list_exchange_open_positions

        exch = list_exchange_open_positions(
            conn, rest=rest, config=config, market=None, run_id=run_id
        )
        for p in exch:
            if p.get("market") == "usdt_m":
                open_fut_count += 1
                futures_unrealized += float(p.get("pnl_usdt") or 0)
                futures_margin += float(p.get("margin_usdt") or 0)
                continue
            open_spot_count += 1
            value = float(p.get("value_usdt") or 0)
            positions_value += value
            coin_holdings.append(
                {
                    "symbol": p["symbol"],
                    "market": "spot",
                    "quantity": float(p["quantity"]),
                    "price": float(p.get("mark_price") or p.get("entry_price") or 0),
                    "value_usdt": round(value, 2),
                    "entry_cost_usdt": float(p.get("entry_cost_usdt") or value),
                    "pnl_usdt": float(p.get("pnl_usdt") or 0),
                    "pnl_pct": float(p.get("pnl_pct") or 0),
                }
            )
        from trading.exchange_balances import fetch_futures_account_equity

        fut_equity_ov = fetch_futures_account_equity(config or {})
        if fut_equity_ov is not None:
            futures_equity = float(fut_equity_ov)
        else:
            futures_equity = futures_cash + futures_margin + futures_unrealized
    else:
        rows = conn.execute(
            "SELECT * FROM positions WHERE status='open' AND run_id=?",
            (run_id,),
        ).fetchall()
        positions = [dict(r) for r in rows]
        spot_positions = [p for p in positions if (p.get("market") or "spot") == "spot"]
        futures_positions = [p for p in positions if p.get("market") == "usdt_m"]
        open_spot_count = len(spot_positions)
        open_fut_count = len(futures_positions)

        by_symbol: dict[str, dict[str, float]] = {}
        for pos in spot_positions:
            sym = pos["symbol"]
            bucket = by_symbol.setdefault(
                sym,
                {
                    "quantity": 0.0,
                    "entry_cost_usdt": 0.0,
                    "entry_price": float(pos["entry_price"]),
                },
            )
            bucket["quantity"] += float(pos["quantity"])
            bucket["entry_cost_usdt"] += float(pos["entry_cost_usdt"])

        spot_fallbacks = {
            sym: float(agg["entry_price"] or 0) for sym, agg in by_symbol.items()
        }
        spot_marks = resolve_mark_prices(
            conn, sorted(by_symbol.keys()), rest, spot_fallbacks, market="spot"
        )
        for sym, agg in by_symbol.items():
            price = spot_marks.get(sym, agg["entry_price"])
            if not price or price <= 0:
                continue
            quantity = agg["quantity"]
            value = quantity * price
            entry_cost = agg["entry_cost_usdt"] or value
            pnl_usdt, pnl_pct = unrealized_pnl(entry_cost, quantity, price, fee_rate)
            positions_value += value
            coin_holdings.append(
                {
                    "symbol": sym,
                    "market": "spot",
                    "quantity": quantity,
                    "price": price,
                    "value_usdt": round(value, 2),
                    "entry_cost_usdt": round(entry_cost, 2),
                    "pnl_usdt": round(pnl_usdt, 2),
                    "pnl_pct": round(pnl_pct, 2),
                }
            )

        fut_fallbacks = {p["symbol"]: float(p["entry_price"]) for p in futures_positions}
        fut_marks = resolve_mark_prices(
            conn,
            sorted({p["symbol"] for p in futures_positions}),
            rest,
            fut_fallbacks,
            market="usdt_m",
        )
        for pos in futures_positions:
            side = str(pos.get("position_side") or "LONG").upper()
            if side not in ("LONG", "SHORT"):
                side = "LONG"
            mark = fut_marks.get(pos["symbol"], float(pos["entry_price"]))
            pnl_usdt, _ = unrealized_pnl_futures(
                side=side,  # type: ignore[arg-type]
                entry_price=float(pos["entry_price"]),
                mark_price=mark,
                quantity=float(pos["quantity"]),
            )
            futures_unrealized += pnl_usdt
            futures_margin += float(pos.get("margin_usdt") or pos["entry_cost_usdt"] or 0)
        futures_equity = futures_cash + futures_margin + futures_unrealized

    coin_holdings.sort(key=lambda h: h["value_usdt"], reverse=True)

    spot_equity = spot_cash + positions_value
    total = spot_equity + futures_equity

    holdings: list[dict[str, Any]] = []
    if spot_cash > 0:
        holdings.append(
            {
                "symbol": "USDT",
                "market": "spot",
                "quantity": round(spot_cash, 2),
                "price": 1.0,
                "value_usdt": round(spot_cash, 2),
                "entry_cost_usdt": round(spot_cash, 2),
                "pnl_usdt": 0.0,
                "pnl_pct": 0.0,
                "weight_pct": round(spot_cash / total * 100, 1) if total else 100.0,
            }
        )
    if futures_cash > 0 or open_fut_count > 0 or (exchange_mode and futures_equity > 0):
        holdings.append(
            {
                "symbol": "USDT-M",
                "market": "usdt_m",
                "quantity": round(futures_equity, 2),
                "price": 1.0,
                "value_usdt": round(futures_equity, 2),
                "entry_cost_usdt": round(futures_cash + futures_margin, 2),
                "pnl_usdt": round(futures_unrealized, 2),
                "pnl_pct": 0.0,
                "weight_pct": round(futures_equity / total * 100, 1) if total else 0.0,
            }
        )
    for item in coin_holdings:
        item["weight_pct"] = round(item["value_usdt"] / total * 100, 1) if total else 0.0
        holdings.append(item)

    return {
        "cash_usdt": round(spot_cash, 2),
        "positions_value_usdt": round(positions_value, 2),
        "total_usdt": round(total, 2),
        "open_positions": open_spot_count,
        "open_futures_positions": open_fut_count,
        "holdings": holdings,
        "wallets": {
            "spot": round(spot_cash, 2),
            "usdt_m": round(futures_cash, 2),
        },
        "spot_equity_usdt": round(spot_equity, 2),
        "futures_equity_usdt": round(futures_equity, 2),
        "futures_margin_usdt": round(futures_margin, 2),
        "futures_unrealized_pnl_usdt": round(futures_unrealized, 2),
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
    # 资金曲线默认按现货钱包（兼容旧逻辑）；合计曲线用 portfolio 末端 mark
    snapshots = conn.execute(
        """SELECT timestamp, balance_usdt, event FROM account_snapshots
           WHERE run_id=? AND COALESCE(wallet, 'spot')='spot'
           ORDER BY id ASC""",
        (run_id,),
    ).fetchall()
    if limit and len(snapshots) > limit:
        snapshots = snapshots[-limit:]

    if is_exchange_execution(config):
        trades = conn.execute(
            """SELECT side, price, quantity, position_id, signal_time, market
               FROM trade_records
               WHERE mode IN ('binance_demo', 'live') AND run_id=? AND market='spot'
                 AND exchange_order_id IS NOT NULL
                 AND TRIM(CAST(exchange_order_id AS TEXT)) != ''
               ORDER BY signal_time ASC, id ASC""",
            (run_id,),
        ).fetchall()
    else:
        trades = conn.execute(
            """SELECT side, price, quantity, position_id, signal_time, market
               FROM trade_records
               WHERE mode='paper' AND run_id=? AND market='spot'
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
    *,
    exchange_baseline: float | None = None,
) -> float:
    """月初基准资产：上月末最后一点，或交易所基准，或本月首个有效快照，或初始资金。"""
    last_before: float | None = None
    first_in_month: float | None = None
    for pt in curve:
        ts = pt["timestamp"]
        bal = float(pt["balance"])
        if ts < month_start:
            last_before = bal
        elif first_in_month is None and bal > 0:
            first_in_month = bal
    if last_before is not None and last_before > 0:
        return last_before
    # 切到 Demo 当月：优先用模拟盘资金基准，避免落到本地 paper.initial(如 1500)
    if exchange_baseline is not None and exchange_baseline > 0:
        return float(exchange_baseline)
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
    monitor_ref: Any | None = None,
) -> dict[str, Any]:
    start = month_start_iso()
    baseline = resolve_equity_baseline(
        conn, config=config, monitor_ref=monitor_ref, run_id=run_id
    )
    if baseline > 0:
        initial_balance = baseline

    if is_exchange_execution(config):
        row = conn.execute(
            """SELECT COUNT(*) as n, AVG(pnl_pct) as avg_pnl,
                      SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) as wins
               FROM trade_records
               WHERE mode IN ('binance_demo', 'live', 'live_futures')
                 AND side IN ('sell', 'close_long', 'close_short')
                 AND pnl_usdt IS NOT NULL
                 AND exchange_order_id IS NOT NULL
                 AND TRIM(CAST(exchange_order_id AS TEXT)) != ''
                 AND signal_time >= ?""",
            (start,),
        ).fetchone()
    else:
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
    start_equity = month_start_equity(
        curve,
        start,
        initial_balance,
        exchange_baseline=baseline if is_exchange_execution(config) else None,
    )
    sql = """SELECT COALESCE(SUM(delta_usdt), 0) AS total
             FROM account_snapshots
             WHERE run_id=? AND event IN ('deposit', 'withdraw')
               AND COALESCE(wallet, 'spot')='spot'"""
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
