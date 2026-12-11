"""策略复盘事件：结构化写入 SQLite，便于按仓位/类型回放盈亏原因。

本地 logger 仍用于运维排障；本表面向「事后衡量策略是否合适」的可查询记录。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


def log_strategy_event(
    db: Any,
    conn: Any | None = None,
    *,
    event_type: str,
    symbol: str | None = None,
    market: str = "usdt_m",
    exchange: str = "binance",
    position_id: int | None = None,
    side: str | None = None,
    alert_type: str | None = None,
    score: float | None = None,
    price: float | None = None,
    pnl_pct: float | None = None,
    peak_pnl_pct: float | None = None,
    close_pct: float | None = None,
    level_key: str | None = None,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    event_time: datetime | None = None,
    run_id: str | None = None,
) -> int | None:
    """写入一条策略事件。db 不可用或失败时仅打 debug，不影响交易路径。"""
    if db is None or not hasattr(db, "insert_strategy_event"):
        return None
    now = event_time or datetime.now(timezone.utc)
    payload = {
        "event_type": str(event_type),
        "event_time": now.isoformat(),
        "symbol": symbol,
        "market": market,
        "exchange": exchange or "binance",
        "position_id": position_id,
        "side": side,
        "alert_type": alert_type,
        "score": score,
        "price": price,
        "pnl_pct": pnl_pct,
        "peak_pnl_pct": peak_pnl_pct,
        "close_pct": close_pct,
        "level_key": level_key,
        "reason": (reason or "")[:500] or None,
        "details": details or {},
        "run_id": run_id,
    }
    try:
        if conn is not None:
            return db.insert_strategy_event(conn, payload)
        with db.session() as c:
            return db.insert_strategy_event(c, payload)
    except Exception as exc:
        logger.debug("strategy_event write failed type=%s: %s", event_type, exc)
        return None
