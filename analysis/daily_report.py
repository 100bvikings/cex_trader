"""每日盈亏报表 — 按北京时间自然日汇总已平仓 round-trip。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from core.timezone_util import SHANGHAI, now_shanghai, shanghai_today, sqlite_shanghai_date
from trading.order_no import make_alert_no


def _parse_iso(iso: str) -> datetime:
    dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _hold_hours(buy_time: str, sell_time: str) -> float:
    delta = _parse_iso(sell_time) - _parse_iso(buy_time)
    return round(max(delta.total_seconds(), 0) / 3600, 2)


def _alert_no_for_trade(conn: sqlite3.Connection, order_no: str | None, symbol: str, signal_time: str) -> str | None:
    if order_no:
        row = conn.execute(
            "SELECT alert_no FROM alert_log WHERE trade_order_no=? LIMIT 1",
            (order_no,),
        ).fetchone()
        if row and row["alert_no"]:
            return row["alert_no"]
    try:
        return make_alert_no(symbol, _parse_iso(signal_time))
    except (ValueError, TypeError):
        return None


# 交易所成交模式；报表默认只认这些（不再把旧 paper 本地单算进来）
# 交易所真实成交：币安 Demo/实盘 + OKX/Bitget 等所内 mode=venue
EXCHANGE_TRADE_MODES = ("binance_demo", "live", "live_futures", "venue")
CLOSE_SIDES = ("sell", "close_long", "close_short")
OPEN_SIDES = ("buy", "open_long", "open_short")


def fetch_sell_trades_for_day(
    conn: sqlite3.Connection,
    report_date: str,
    *,
    run_id: str = "live",
    modes: tuple[str, ...] | list[str] | None = None,
    require_exchange_order: bool = True,
    exchange: str | None = None,
) -> list[sqlite3.Row]:
    """按日拉取平仓成交。默认只统计币安 Demo/实盘且带 exchange_order_id 的单。"""
    date_expr = sqlite_shanghai_date("signal_time")
    use_modes = tuple(modes) if modes else EXCHANGE_TRADE_MODES
    placeholders = ",".join("?" for _ in use_modes)
    side_ph = ",".join("?" for _ in CLOSE_SIDES)
    sql = f"""SELECT * FROM trade_records
            WHERE mode IN ({placeholders})
              AND side IN ({side_ph})
              AND pnl_usdt IS NOT NULL
              AND {date_expr}=?
              AND (run_id=? OR run_id IS NULL)"""
    params: list[Any] = [*use_modes, *CLOSE_SIDES, report_date, run_id]
    if require_exchange_order:
        sql += " AND exchange_order_id IS NOT NULL AND TRIM(CAST(exchange_order_id AS TEXT)) != ''"
    if exchange and exchange not in ("all", ""):
        sql += " AND LOWER(COALESCE(exchange, 'binance'))=?"
        params.append(exchange.lower())
    sql += " ORDER BY signal_time ASC, id ASC"
    return conn.execute(sql, params).fetchall()


def build_round_trip_item(
    conn: sqlite3.Connection,
    sell: sqlite3.Row,
) -> dict[str, Any] | None:
    pos_id = sell["position_id"]
    if pos_id is None:
        return None
    open_ph = ",".join("?" for _ in OPEN_SIDES)
    buy = conn.execute(
        f"""SELECT * FROM trade_records
            WHERE position_id=? AND side IN ({open_ph})
            ORDER BY id ASC LIMIT 1""",
        (pos_id, *OPEN_SIDES),
    ).fetchone()
    if not buy:
        return None

    peak_row = conn.execute("SELECT peak_price FROM positions WHERE id=?", (pos_id,)).fetchone()
    peak_price = float(peak_row["peak_price"]) if peak_row and peak_row["peak_price"] is not None else None

    buy_fee = float(buy["fee_usdt"] or 0) if "fee_usdt" in buy.keys() else 0.0
    sell_fee = float(sell["fee_usdt"] or 0) if "fee_usdt" in sell.keys() else 0.0

    return {
        "position_id": int(pos_id),
        "symbol": sell["symbol"],
        "buy_trade_id": int(buy["id"]),
        "sell_trade_id": int(sell["id"]),
        "buy_price": float(buy["price"]),
        "sell_price": float(sell["price"]),
        "buy_amount_usdt": float(buy["cost_usdt"]),
        "sell_amount_usdt": float(sell["cost_usdt"]),
        "buy_time": buy["signal_time"],
        "sell_time": sell["signal_time"],
        "buy_alert_type": buy["alert_type"],
        "sell_alert_type": sell["alert_type"],
        "buy_alert_level": buy["alert_level"],
        "sell_alert_level": sell["alert_level"],
        "buy_alert_no": _alert_no_for_trade(conn, buy["order_no"], buy["symbol"], buy["signal_time"]),
        "sell_alert_no": _alert_no_for_trade(conn, sell["order_no"], sell["symbol"], sell["signal_time"]),
        "buy_order_no": buy["order_no"],
        "sell_order_no": sell["order_no"],
        "pnl_usdt": float(sell["pnl_usdt"]),
        "pnl_pct": float(sell["pnl_pct"] or 0),
        "hold_hours": _hold_hours(buy["signal_time"], sell["signal_time"]),
        "fee_usdt": round(buy_fee + sell_fee, 4),
        "peak_price": peak_price,
    }


def build_items_for_day(
    conn: sqlite3.Connection,
    report_date: str,
    *,
    run_id: str = "live",
    exchange: str | None = None,
) -> list[dict[str, Any]]:
    sells = fetch_sell_trades_for_day(
        conn, report_date, run_id=run_id, exchange=exchange
    )
    items: list[dict[str, Any]] = []
    for sell in sells:
        item = build_round_trip_item(conn, sell)
        if item:
            if "exchange" in sell.keys():
                item["exchange"] = sell["exchange"] or "binance"
            items.append(item)
    return items


def summarize_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    if not items:
        return {
            "total_pnl_usdt": 0.0,
            "closed_count": 0,
            "win_count": 0,
            "loss_count": 0,
            "avg_pnl_pct": None,
            "avg_hold_hours": None,
        }
    total_pnl = sum(i["pnl_usdt"] for i in items)
    wins = sum(1 for i in items if i["pnl_usdt"] > 0)
    losses = sum(1 for i in items if i["pnl_usdt"] <= 0)
    avg_pct = sum(i["pnl_pct"] for i in items) / len(items)
    avg_hold = sum(i["hold_hours"] for i in items) / len(items)
    return {
        "total_pnl_usdt": round(total_pnl, 2),
        "closed_count": len(items),
        "win_count": wins,
        "loss_count": losses,
        "avg_pnl_pct": round(avg_pct, 2),
        "avg_hold_hours": round(avg_hold, 2),
    }


def pie_by_symbol(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_sym: dict[str, float] = {}
    for item in items:
        by_sym[item["symbol"]] = by_sym.get(item["symbol"], 0.0) + item["pnl_usdt"]
    out = [
        {
            "symbol": sym,
            "pnl_usdt": round(pnl, 2),
            "abs_pnl_usdt": round(abs(pnl), 2),
        }
        for sym, pnl in sorted(by_sym.items(), key=lambda x: -abs(x[1]))
    ]
    return out


def item_to_api(row: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    return d


REPORT_EXCHANGES = ("binance", "okx", "bitget")


def generate_and_save_daily_report(
    db: Any,
    report_date: str,
    *,
    run_id: str = "live",
    exchange: str = "binance",
) -> dict[str, Any]:
    """构建并持久化指定日期、指定交易所的报表（幂等：先删后写）。"""
    with db.session() as conn:
        items = build_items_for_day(
            conn, report_date, run_id=run_id, exchange=exchange
        )
        summary = summarize_items(items)
        db.save_daily_report(
            conn,
            report_date,
            summary,
            items,
            run_id=run_id,
            exchange=exchange,
        )
    return summary


def generate_and_save_daily_reports_all_venues(
    db: Any,
    report_date: str,
    *,
    run_id: str = "live",
    exchanges: tuple[str, ...] = REPORT_EXCHANGES,
) -> dict[str, dict[str, Any]]:
    """为每个交易所各落一份日报。"""
    out: dict[str, dict[str, Any]] = {}
    for ex in exchanges:
        out[ex] = generate_and_save_daily_report(
            db, report_date, run_id=run_id, exchange=ex
        )
    return out


def is_today(report_date: str) -> bool:
    return report_date == shanghai_today()


def yesterday_shanghai() -> str:
    return (now_shanghai() - timedelta(days=1)).strftime("%Y-%m-%d")
