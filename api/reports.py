"""每日盈亏报表 API 辅助。"""

from __future__ import annotations

from typing import Any

from analysis.daily_report import (
    build_items_for_day,
    is_today,
    pie_by_symbol,
    summarize_items,
)
from analysis.db import Database
from core.timezone_util import shanghai_today


def _summary_dict(summary: dict[str, Any], *, report_date: str, live: bool, generated_at: str | None = None) -> dict[str, Any]:
    return {
        "report_date": report_date,
        "total_pnl_usdt": summary["total_pnl_usdt"],
        "closed_count": summary["closed_count"],
        "win_count": summary["win_count"],
        "loss_count": summary["loss_count"],
        "avg_pnl_pct": summary.get("avg_pnl_pct"),
        "avg_hold_hours": summary.get("avg_hold_hours"),
        "generated_at": generated_at,
        "live": live,
    }


def _row_to_item(row: Any) -> dict[str, Any]:
    return dict(row)


def fetch_daily_report(
    db: Database,
    report_date: str,
    *,
    limit: int = 10,
    offset: int = 0,
    run_id: str = "live",
    exchange: str | None = None,
) -> dict[str, Any]:
    live = is_today(report_date)
    venue = (exchange or "").strip().lower() or None
    if venue in ("all", ""):
        venue = None

    with db.session() as conn:
        # 今日始终 live；指定单所时优先读落库，无则实时算
        if live:
            items_all = build_items_for_day(
                conn, report_date, run_id=run_id, exchange=venue
            )
            summary = summarize_items(items_all)
            pie = pie_by_symbol(items_all)
            total = len(items_all)
            page_items = items_all[offset : offset + limit]
            return {
                "date": report_date,
                "live": True,
                "venue": venue or "all",
                "summary": _summary_dict(summary, report_date=report_date, live=True),
                "items": page_items,
                "total": total,
                "pie": pie,
            }

        if venue:
            if db.has_daily_report(conn, report_date, exchange=venue):
                row = db.get_daily_report_summary(conn, report_date, exchange=venue)
                summary = {
                    "total_pnl_usdt": float(row["total_pnl_usdt"]),
                    "closed_count": int(row["closed_count"]),
                    "win_count": int(row["win_count"]),
                    "loss_count": int(row["loss_count"]),
                    "avg_pnl_pct": row["avg_pnl_pct"],
                    "avg_hold_hours": row["avg_hold_hours"],
                }
                total = db.count_daily_report_items(
                    conn, report_date, exchange=venue
                )
                rows = db.get_daily_report_items(
                    conn, report_date, limit=limit, offset=offset, exchange=venue
                )
                pie = db.get_daily_report_pie(conn, report_date, exchange=venue)
                return {
                    "date": report_date,
                    "live": False,
                    "venue": venue,
                    "summary": _summary_dict(
                        summary,
                        report_date=report_date,
                        live=False,
                        generated_at=row["generated_at"],
                    ),
                    "items": [_row_to_item(r) for r in rows],
                    "total": total,
                    "pie": pie,
                }
            items_all = build_items_for_day(
                conn, report_date, run_id=run_id, exchange=venue
            )
            summary = summarize_items(items_all)
            pie = pie_by_symbol(items_all)
            total = len(items_all)
            page_items = items_all[offset : offset + limit]
            return {
                "date": report_date,
                "live": True,
                "venue": venue,
                "summary": _summary_dict(summary, report_date=report_date, live=True),
                "items": page_items,
                "total": total,
                "pie": pie,
            }

        # venue=all：有任一所落库则汇总各所；否则实时全量
        if db.has_daily_report(conn, report_date, exchange="binance") or db.has_daily_report(
            conn, report_date, exchange="okx"
        ) or db.has_daily_report(conn, report_date, exchange="bitget"):
            # 聚合三所落库
            items_all: list[dict[str, Any]] = []
            generated_at = None
            for ex in ("binance", "okx", "bitget"):
                if not db.has_daily_report(conn, report_date, exchange=ex):
                    continue
                row = db.get_daily_report_summary(conn, report_date, exchange=ex)
                if row and row["generated_at"]:
                    generated_at = row["generated_at"]
                rows = db.get_daily_report_items(
                    conn, report_date, limit=10_000, offset=0, exchange=ex
                )
                for r in rows:
                    d = _row_to_item(r)
                    d["exchange"] = ex
                    items_all.append(d)
            summary = summarize_items(items_all)
            pie = pie_by_symbol(items_all)
            total = len(items_all)
            page_items = items_all[offset : offset + limit]
            return {
                "date": report_date,
                "live": False,
                "venue": "all",
                "summary": _summary_dict(
                    summary,
                    report_date=report_date,
                    live=False,
                    generated_at=generated_at,
                ),
                "items": page_items,
                "total": total,
                "pie": pie,
            }

        items_all = build_items_for_day(conn, report_date, run_id=run_id, exchange=None)
        summary = summarize_items(items_all)
        pie = pie_by_symbol(items_all)
        total = len(items_all)
        page_items = items_all[offset : offset + limit]
        return {
            "date": report_date,
            "live": True,
            "venue": "all",
            "summary": _summary_dict(summary, report_date=report_date, live=True),
            "items": page_items,
            "total": total,
            "pie": pie,
        }


def fetch_report_dates(
    db: Database,
    *,
    limit: int = 30,
    offset: int = 0,
    run_id: str = "live",
    exchange: str | None = None,
) -> dict[str, Any]:
    today = shanghai_today()
    venue = (exchange or "").strip().lower() or None
    if venue in ("all", ""):
        venue = None

    with db.session() as conn:
        rows = db.list_daily_report_dates(
            conn, limit=limit, offset=offset, exchange=venue
        )
        total = db.count_daily_reports(conn, exchange=venue)
        items = [
            {
                "report_date": r["report_date"],
                "total_pnl_usdt": float(r["total_pnl_usdt"]),
                "closed_count": int(r["closed_count"]),
                "win_count": int(r["win_count"]),
                "loss_count": int(r["loss_count"]),
                "generated_at": r["generated_at"] if "generated_at" in r.keys() else None,
                "live": False,
                "venue": venue or (r["exchange"] if "exchange" in r.keys() else "all"),
            }
            for r in rows
        ]

    if offset == 0 and not any(i["report_date"] == today for i in items):
        with db.session() as conn:
            live_items = build_items_for_day(
                conn, today, run_id=run_id, exchange=venue
            )
            live_summary = summarize_items(live_items)
        items.insert(
            0,
            {
                "report_date": today,
                "total_pnl_usdt": live_summary["total_pnl_usdt"],
                "closed_count": live_summary["closed_count"],
                "win_count": live_summary["win_count"],
                "loss_count": live_summary["loss_count"],
                "generated_at": None,
                "live": True,
                "venue": venue or "all",
            },
        )

    return {
        "items": items,
        "total": total
        + (
            1
            if offset == 0 and today not in {r["report_date"] for r in rows}
            else 0
        ),
        "venue": venue or "all",
    }
