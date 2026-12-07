"""非币安所合约硬止损巡检（OKX/Bitget 合成仓不在本地 positions 表）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from core.models import AlertLevel, Market, ScoreBreakdown
from core.profit_management import effective_stop_loss_pct
from core.sell_detector import SellSignal

logger = logging.getLogger(__name__)


@dataclass
class VenueFuturesStopHit:
    venue: str
    position: dict[str, Any]
    sell: SellSignal
    pnl_pct: float


def _pnl_pct(side: str, entry: float, mark: float) -> float:
    if entry <= 0 or mark <= 0:
        return 0.0
    if str(side).upper() == "SHORT":
        return (entry - mark) / entry * 100.0
    return (mark - entry) / entry * 100.0


def evaluate_venue_futures_hard_stops(
    *,
    venue: str,
    positions: list[dict[str, Any]],
    config: dict[str, Any],
    signal_time: datetime | None = None,
) -> list[VenueFuturesStopHit]:
    """评估所内合约仓硬止损（v1：仅硬 SL，全平）。"""
    now = signal_time or datetime.now(timezone.utc)
    risk = (config.get("scoring") or {}).get("sell_risk") or {}
    fut_paper_risk = ((config.get("trading") or {}).get("futures_paper") or {}).get(
        "risk"
    ) or {}
    fut_risk = {**risk, **fut_paper_risk}
    sl = effective_stop_loss_pct(
        config,
        "futures",
        float(fut_risk.get("stop_loss_pct", 4)),
    )
    hits: list[VenueFuturesStopHit] = []
    for pos in positions or []:
        symbol = str(pos.get("symbol") or "").upper()
        if not symbol.endswith("USDT"):
            continue
        side = str(pos.get("position_side") or "LONG").upper()
        if side not in ("LONG", "SHORT"):
            continue
        entry = float(pos.get("entry_price") or 0)
        mark = float(pos.get("mark_price") or 0)
        qty = float(pos.get("quantity") or 0)
        close_sz = float(pos.get("close_size") or qty)
        if entry <= 0 or mark <= 0 or qty <= 0 or close_sz <= 0:
            continue
        pnl = _pnl_pct(side, entry, mark)
        if pnl > -float(sl):
            continue
        sell = SellSignal(
            symbol=symbol,
            market=Market.USDT_M,
            alert_type="SELL_STOP_LOSS",
            level=AlertLevel.A,
            score=ScoreBreakdown(),
            price=mark,
            reason=(
                f"venue fut hard stop {side} {pnl:.2f}% <= -{sl}% "
                f"(entry={entry} mark={mark})"
            ),
            signal_time=now,
            hard_rule=True,
            close_pct=100.0,
        )
        hits.append(
            VenueFuturesStopHit(venue=venue, position=pos, sell=sell, pnl_pct=pnl)
        )
    return hits
