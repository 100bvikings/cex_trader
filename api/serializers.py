"""API 序列化。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from core.alert_direction import alert_direction_fields
from core.models import AlertSignal
from core.signal_sources import infer_signal_source, source_label_zh
from trading.order_no import make_alert_no


def alert_signal_to_dict(signal: AlertSignal) -> dict[str, Any]:
    source = str(getattr(signal, "signal_source", "") or "").strip() or infer_signal_source(
        signal.alert_type
    )
    return {
        "symbol": signal.symbol,
        "market": signal.market.value,
        "alert_type": signal.alert_type,
        "alert_level": signal.level.value,
        "score": signal.score.total,
        "score_breakdown": signal.score.to_dict(),
        "price": signal.price,
        "signal_time": signal.signal_time.isoformat(),
        "message": signal.message,
        "alert_no": make_alert_no(signal.symbol, signal.signal_time),
        "exchange": getattr(signal, "exchange", None) or "binance",
        "venues_seen": list(getattr(signal, "venues_seen", None) or []),
        "signal_source": source,
        "signal_source_label": source_label_zh(source),
        **alert_direction_fields(
            signal.alert_type,
            score_breakdown=signal.score.to_dict() if signal.score else None,
        ),
        "metrics": {
            "change_1m_pct": signal.metrics.change_1m_pct,
            "change_5m_pct": signal.metrics.change_5m_pct,
            "change_15m_pct": signal.metrics.change_15m_pct,
            "change_1h_pct": signal.metrics.change_1h_pct,
            "change_24h_pct": signal.metrics.change_24h_pct,
            "volume_ratio_5m": signal.metrics.volume_ratio_5m,
            "triggered_windows": signal.metrics.triggered_windows,
        },
    }


def row_to_alert(row: Any) -> dict[str, Any]:
    breakdown = {}
    if row["score_breakdown"]:
        try:
            breakdown = json.loads(row["score_breakdown"])
        except json.JSONDecodeError:
            breakdown = {}
    keys = row.keys() if hasattr(row, "keys") else []
    venues_seen: list[str] = []
    if "venues_seen" in keys and row["venues_seen"]:
        try:
            raw = json.loads(row["venues_seen"])
            if isinstance(raw, list):
                venues_seen = [str(x) for x in raw]
        except (json.JSONDecodeError, TypeError):
            venues_seen = []
    exchange = "binance"
    if "exchange" in keys and row["exchange"]:
        exchange = str(row["exchange"]).lower()
    signal_source = ""
    if "signal_source" in keys and row["signal_source"]:
        signal_source = str(row["signal_source"]).strip()
    if not signal_source:
        signal_source = infer_signal_source(str(row["alert_type"] or ""))
    return {
        "id": row["id"],
        "symbol": row["symbol"],
        "market": row["market"],
        "alert_type": row["alert_type"],
        "alert_level": row["alert_level"],
        "score": row["score"],
        "score_breakdown": breakdown,
        "price": row["price"],
        "signal_time": row["signal_time"],
        "message": row["message"],
        "trade_order_no": row["trade_order_no"] if "trade_order_no" in keys else None,
        "alert_no": row["alert_no"] if "alert_no" in keys else None,
        "exchange": exchange,
        "venues_seen": venues_seen,
        "signal_source": signal_source,
        "signal_source_label": source_label_zh(signal_source),
        **alert_direction_fields(
            str(row["alert_type"] or ""),
            trade_order_no=row["trade_order_no"] if "trade_order_no" in keys else None,
            score_breakdown=breakdown if isinstance(breakdown, dict) else None,
        ),
    }


def row_to_trade(row: Any) -> dict[str, Any]:
    data = dict(row)
    alert_no = None
    try:
        ts = datetime.fromisoformat(str(row["signal_time"]).replace("Z", "+00:00"))
        alert_no = make_alert_no(row["symbol"], ts)
    except (ValueError, TypeError, KeyError):
        pass
    data["alert_no"] = alert_no
    return data
