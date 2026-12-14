"""策略分析：只按已完整平仓的仓位统计，不把分批成交当作独立信号。"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import groupby
from typing import Any

from analysis.daily_report import CLOSE_SIDES, OPEN_SIDES
from analysis.db import Database
from analysis.trip_metrics import summarize_trips
from api.backtests import current_backtest
from core.signal_sources import infer_signal_source
from core.timezone_util import SHANGHAI, now_shanghai, parse_iso_to_utc_timestamp

MODES = {
    "live": "live",
    "live_futures": "live",
    "binance_demo": "demo",
    "paper": "paper",
    "paper_futures": "paper",
}
DIRECTIONS = {"open_long": "LONG", "open_short": "SHORT", "buy": "SPOT"}
GROUPS = ("entry_type", "source", "side", "exit_type")
METRICS = (
    "trades", "wins", "losses", "win_rate", "net_pnl_usdt", "profit_factor",
    "avg_win_usdt", "avg_loss_usdt", "avg_hold_hours",
)


def _closed_trips(conn: sqlite3.Connection, start: datetime | None, now: datetime):
    # 先按仓位取完整流水，再用最后一次平仓时间截取区间，保留跨期分批盈亏。
    # 同一开仓单可能有多条告警；先去重，避免 JOIN 放大盈亏。
    rows = conn.execute(
        """
        WITH sources AS (
            SELECT trade_order_no, MAX(signal_source) AS source
            FROM alert_log
            WHERE COALESCE(run_id, 'live') = 'live' AND exchange = 'binance'
              AND trade_order_no IS NOT NULL AND trade_order_no <> ''
            GROUP BY trade_order_no
        )
        SELECT t.position_id, t.side, t.mode, t.alert_type, t.signal_time, t.pnl_usdt,
               t.fee_usdt, p.funding_paid_usdt, s.source
        FROM trade_records t
        JOIN positions p ON p.id = t.position_id
        LEFT JOIN sources s ON s.trade_order_no = t.order_no
        WHERE p.status = 'closed' AND p.exchange = 'binance' AND t.exchange = 'binance'
          AND COALESCE(p.run_id, 'live') = 'live' AND COALESCE(t.run_id, 'live') = 'live'
        ORDER BY t.position_id, julianday(t.signal_time), t.id
        """
    )
    lower = start.timestamp() if start else float("-inf")
    upper = now.timestamp()
    for _, records in groupby(rows, key=lambda row: row["position_id"]):
        fills = list(records)
        entry = next((r for r in fills if r["side"] in OPEN_SIDES), None)
        exits = [r for r in fills if r["side"] in CLOSE_SIDES]
        if not entry or not exits or any(r["pnl_usdt"] is None for r in exits):
            continue
        mode = MODES.get(entry["mode"])
        if not mode or any(MODES.get(r["mode"]) != mode for r in exits):
            continue
        last = exits[-1]
        try:
            end = parse_iso_to_utc_timestamp(last["signal_time"])
            begin = parse_iso_to_utc_timestamp(entry["signal_time"])
        except (TypeError, ValueError, OverflowError):
            continue
        if not lower <= end <= upper or begin > end:
            continue
        signal = entry["alert_type"] or "unknown"
        source = entry["source"]
        if signal == "MANUAL_OPEN":
            source = "manual"
        elif not source:
            source = infer_signal_source(signal) if signal != "unknown" else "unknown"
        # 平仓 pnl 已扣分摊的开仓手续费与平仓手续费；资金费按仓位只扣一次。
        funding = float(entry["funding_paid_usdt"] or 0)
        yield mode, {
            "entry_type": signal,
            "source": source,
            "side": DIRECTIONS[entry["side"]],
            "exit_type": last["alert_type"] or "unknown",
            "net_pnl_usdt": sum(r["pnl_usdt"] for r in exits) - funding,
            "funding_usdt": funding,
            "fees_usdt": sum(r["fee_usdt"] or 0 for r in fills),
            "hold_hours": (end - begin) / 3600,
        }


def _metrics(stats: dict[str, Any]) -> dict[str, Any]:
    return {key: stats[key] for key in METRICS}


def _summarize(trips: list[dict[str, Any]]) -> dict[str, Any]:
    result = {"metrics": _metrics(summarize_trips(trips, initial=0))}
    for dimension in GROUPS:
        groups = defaultdict(list)
        for trip in trips:
            groups[trip[dimension]].append(trip)
        result[f"by_{dimension}"] = {
            key: _metrics(summarize_trips(items, initial=0)) for key, items in groups.items()
        }
    return result


def build_strategy_analysis(db: Database, days: int, *, now: datetime | None = None) -> dict[str, Any]:
    now = (now or now_shanghai()).astimezone(SHANGHAI)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1) if days else None
    trips = defaultdict(list)
    with db.session() as conn:
        for mode, trip in _closed_trips(conn, start, now):
            trips[mode].append(trip)
    books = {mode: _summarize(trips[mode]) for mode in ("live", "demo", "paper")}

    # 门禁只保存各维度汇总和最佳/最差样本；不能拼接样本来推算时间子区间。
    baseline = current_backtest()
    reference = None
    if baseline:
        result = baseline["result"]
        summary = {"metrics": _metrics(result["metrics"])}
        for key in ("by_entry_type", "by_side", "by_exit_type"):
            summary[key] = {k: _metrics(v) for k, v in result.get(key, {}).items()}
        if result.get("metrics_is"):
            summary["metrics_is"] = _metrics(result["metrics_is"])
        if result.get("metrics_oos"):
            summary["metrics_oos"] = _metrics(result["metrics_oos"])
        # 当前门禁数据集仅含币安 USDT-M 行情。
        summary["by_source"] = {"binance_market": summary["metrics"]} if summary["metrics"]["trades"] else {}
        books["backtest"] = summary
        ds = baseline.get("dataset") or {}
        reference = {
            "id": baseline["id"],
            "months": ds.get("months"),
            "holdout_months": ds.get("holdout_months")
            or (result.get("diagnostics") or {}).get("holdout_months"),
        }
    return {
        "start": start.date().isoformat() if start else None,
        "end": now.date().isoformat(),
        "books": books,
        "baseline": reference,
    }
