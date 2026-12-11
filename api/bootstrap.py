"""Dashboard 首屏合并接口 — 减少浏览器往返。"""

from __future__ import annotations

from typing import Any

from analysis.db import Database
from api.portfolio import (
    build_month_stats,
    build_portfolio,
    exchange_cash_overrides,
    resolve_equity_baseline,
)
from api.serializers import row_to_alert, row_to_trade
from api.strategy_docs import effective_config
from binance.rest_client import BinanceRestClient
from core.timezone_util import shanghai_today, sqlite_shanghai_date
from trading.mode_util import trading_mode as resolve_trading_mode
from trading.paper import PaperTradingExecutor


def trading_mode_label(mode: str) -> str:
    if mode == "live":
        return "实盘"
    if mode == "binance_demo":
        return "模拟盘"
    if mode == "paper":
        return "本地模拟"
    return mode or "未知"


def build_dashboard_summary(
    db: Database,
    config: dict[str, Any],
    *,
    rest: BinanceRestClient | None = None,
    monitor_ref: Any = None,
    exchange: str | None = None,
) -> dict[str, Any]:
    """exchange: 指定所时胜率/告警今日按该所过滤；None/all 为全所合计。"""
    exch = (exchange or "").strip().lower()
    if exch in ("", "all"):
        exch = ""
    with db.session() as conn:
        initial = resolve_equity_baseline(
            conn, config=config, monitor_ref=monitor_ref, run_id="live"
        )
        today = shanghai_today()
        date_expr = sqlite_shanghai_date("signal_time")
        if exch:
            alerts_today = conn.execute(
                f"""SELECT COUNT(*) as n FROM alert_log
                   WHERE {date_expr} = ?
                     AND LOWER(COALESCE(exchange, 'binance')) = ?""",
                (today, exch),
            ).fetchone()["n"]
        else:
            alerts_today = conn.execute(
                f"""SELECT COUNT(*) as n FROM alert_log
                   WHERE {date_expr} = ?""",
                (today,),
            ).fetchone()["n"]
        # 胜率只统计交易所真实成交（有 exchange_order_id），不含旧本地 paper
        trade_sql = """SELECT COUNT(*) as n, AVG(pnl_pct) as avg_pnl,
                      SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) as wins
               FROM trade_records
               WHERE mode IN ('binance_demo', 'live', 'live_futures', 'venue')
                 AND side IN ('sell', 'close_long', 'close_short')
                 AND pnl_usdt IS NOT NULL
                 AND exchange_order_id IS NOT NULL
                 AND TRIM(CAST(exchange_order_id AS TEXT)) != ''"""
        trade_args: tuple[Any, ...] = ()
        if exch:
            trade_sql += " AND LOWER(COALESCE(exchange, 'binance')) = ?"
            trade_args = (exch,)
        cur = conn.execute(trade_sql, trade_args)
        row = cur.fetchone()
        sells = row["n"] or 0
        wins = row["wins"] or 0
        win_rate = wins / sells * 100 if sells else 0
        spot_ov, fut_ov = exchange_cash_overrides(monitor_ref, config)
        portfolio = build_portfolio(
            conn,
            rest=rest,
            run_id="live",
            initial_balance=initial,
            config=config,
            spot_cash_override=spot_ov,
            futures_cash_override=fut_ov,
        )
        month = build_month_stats(
            conn,
            current_total=portfolio["total_usdt"],
            run_id="live",
            initial_balance=initial,
            rest=rest,
            config=config,
            monitor_ref=monitor_ref,
        )
        # 仅统计合约钱包出入金，避免旧现货 deposit/withdraw 扭曲总盈亏
        net_cash_adj = db.sum_cash_adjustments(
            conn, run_id="live", wallet="usdt_m"
        )

    health = monitor_ref.health() if monitor_ref else {}
    aggressive = bool(monitor_ref and getattr(monitor_ref, "aggressive", False))
    cfg = effective_config(config, aggressive=aggressive)
    trading = cfg.get("trading", {})
    paper_cfg = trading.get("paper", {})
    max_open = PaperTradingExecutor._resolve_max_open(paper_cfg, trading)
    open_fut = int(portfolio.get("open_futures_positions") or 0)
    total = float(portfolio.get("futures_equity_usdt") or portfolio["total_usdt"])
    trading_pnl_usdt = total - initial - net_cash_adj
    total_pnl_pct = (trading_pnl_usdt / initial * 100) if initial > 0 else 0.0
    mode = resolve_trading_mode(config)
    from api.venues import build_venues_list

    venues = build_venues_list(config)
    return {
        "balance": total,
        "cash_usdt": 0.0,
        "positions_value_usdt": portfolio["positions_value_usdt"],
        "holdings": portfolio["holdings"],
        "wallets": {"spot": 0.0, "usdt_m": float(portfolio.get("wallets", {}).get("usdt_m") or 0)},
        "spot_equity_usdt": 0.0,
        "futures_equity_usdt": total,
        "open_positions": 0,
        "open_futures_positions": open_fut,
        "max_open_positions": max_open,
        "remaining_slots": max(0, max_open - open_fut),
        "alerts_today": alerts_today,
        "win_rate": round(win_rate, 1) if sells else None,
        "closed_wins": wins if sells else None,
        "avg_pnl_pct": round(row["avg_pnl"], 2) if sells and row["avg_pnl"] is not None else None,
        "total_pnl_pct": round(total_pnl_pct, 2),
        "net_cash_adjustments": round(net_cash_adj, 2),
        "trading_pnl_usdt": round(trading_pnl_usdt, 2),
        "closed_trades": sells,
        "month": month,
        "trading_mode": mode,
        "trading_mode_label": trading_mode_label(mode),
        "venues": venues.get("items") or [],
        "monitor": health,
    }


def build_dashboard_bootstrap(
    db: Database,
    config: dict[str, Any],
    *,
    rest: BinanceRestClient | None = None,
    monitor_ref: Any = None,
    alerts_limit: int = 20,
    trades_limit: int = 20,
    exchange: str | None = None,
) -> dict[str, Any]:
    alerts_limit = max(1, min(alerts_limit, 100))
    trades_limit = max(1, min(trades_limit, 100))
    summary = build_dashboard_summary(
        db, config, rest=rest, monitor_ref=monitor_ref, exchange=exchange
    )
    with db.session() as conn:
        alerts_total = db.count_alerts(conn)
        alert_rows = db.get_recent_alerts(conn, limit=alerts_limit, offset=0)
        trades_total = db.count_trades(conn)
        trade_rows = db.get_trades(conn, limit=trades_limit, offset=0)
    return {
        "summary": summary,
        "alerts": {
            "items": [row_to_alert(r) for r in alert_rows],
            "total": alerts_total,
        },
        "trades": {
            "items": [row_to_trade(r) for r in trade_rows],
            "total": trades_total,
        },
    }
