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
from core.timezone_util import shanghai_day_utc_iso_bounds, shanghai_today
from trading.mode_util import trading_mode as resolve_trading_mode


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
        day_start, day_end = shanghai_day_utc_iso_bounds(today)
        # 与 /api/alerts 一致：排除现货 / PUMP_SPOT，避免总数与今日口径漂移
        spot_excl = (
            " AND LOWER(COALESCE(market,''))!='spot'"
            " AND UPPER(COALESCE(alert_type,''))!='PUMP_SPOT'"
        )
        if exch:
            alerts_today = conn.execute(
                f"""SELECT COUNT(*) as n FROM alert_log
                   WHERE signal_time >= ? AND signal_time < ?
                     AND LOWER(COALESCE(exchange, 'binance')) = ?
                     {spot_excl}""",
                (day_start, day_end, exch),
            ).fetchone()["n"]
        else:
            alerts_today = conn.execute(
                f"""SELECT COUNT(*) as n FROM alert_log
                   WHERE signal_time >= ? AND signal_time < ?
                     {spot_excl}""",
                (day_start, day_end),
            ).fetchone()["n"]
        # 胜率按仓位净盈亏（避免分批止盈把一仓拆成多笔「赢」）
        from api.trade_stats import position_close_stats

        stats = position_close_stats(
            conn, exchange=exch or None, exchange_only=True
        )
        sells = int(stats["closed_positions"] or 0)
        wins = int(stats["closed_wins"] or 0) if sells else 0
        win_rate = float(stats["win_rate"] or 0) if sells else 0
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

    from api.monitor_status import resolve_monitor_status

    health = resolve_monitor_status(db, config, monitor_ref=monitor_ref)
    aggressive = bool(monitor_ref and getattr(monitor_ref, "aggressive", False))
    cfg = effective_config(config, aggressive=aggressive)
    trading = cfg.get("trading", {})
    fut_cfg = trading.get("futures_paper", {}) or {}
    max_open = int(fut_cfg.get("max_open_positions", trading.get("max_open_positions", 5)))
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
        "avg_pnl_pct": stats.get("avg_fill_pnl_pct"),
        "avg_win_usdt": stats.get("avg_win_usdt"),
        "avg_loss_usdt": stats.get("avg_loss_usdt"),
        "expectancy_usdt": stats.get("expectancy_usdt"),
        "closed_fills": stats.get("closed_fills"),
        "win_rate_basis": "position",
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
    today = shanghai_today()
    with db.session() as conn:
        # 总览告警预览：仅北京时间当天，时间倒序
        alerts_total = db.count_alerts(
            conn, exchange=exchange, start_date=today, end_date=today
        )
        alert_rows = db.get_recent_alerts(
            conn,
            limit=alerts_limit,
            offset=0,
            exchange=exchange,
            start_date=today,
            end_date=today,
        )
        trades_total = db.count_trades(conn, exchange=exchange)
        trade_rows = db.get_trades(
            conn, limit=trades_limit, offset=0, exchange=exchange
        )
    # 便于总览卡片一次取齐：当日条数（与列表口径一致）
    summary = {**summary, "alerts_total": alerts_total, "alerts_today": alerts_total}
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
