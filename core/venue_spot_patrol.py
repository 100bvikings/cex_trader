"""非币安所现货硬止损巡检（OKX 等合成持仓不在本地 positions 表）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from core.models import AlertLevel, Candle, Market, ScoreBreakdown
from core.profit_management import effective_stop_loss_pct
from core.sell_detector import SellDetector, SellSignal

logger = logging.getLogger(__name__)


@dataclass
class VenueStopHit:
    venue: str
    position: dict[str, Any]
    sell: SellSignal
    pnl_pct: float


def evaluate_venue_spot_hard_stops(
    *,
    venue: str,
    positions: list[dict[str, Any]],
    sell_detector: SellDetector,
    fetch_candles: Callable[[str], list[Candle]],
    config: dict[str, Any],
    signal_time: datetime | None = None,
) -> list[VenueStopHit]:
    """评估所内合成现货仓的硬止损/时间止损等（暂不自动分批止盈）。"""
    now = signal_time or datetime.now(timezone.utc)
    sl = effective_stop_loss_pct(
        config,
        "spot",
        float((config.get("scoring") or {}).get("sell_risk", {}).get("stop_loss_pct", 8)),
    )
    hits: list[VenueStopHit] = []
    for pos in positions or []:
        symbol = str(pos.get("symbol") or "").upper()
        if not symbol.endswith("USDT"):
            continue
        entry = float(pos.get("entry_price") or 0)
        mark = float(pos.get("mark_price") or pos.get("price") or 0)
        qty = float(pos.get("quantity") or 0)
        if entry <= 0 or mark <= 0 or qty <= 0:
            continue
        source = str(pos.get("cost_source") or "")
        # 刚用现价种子、几乎无浮盈亏时跳过，避免误砍
        if source == "seed_mark" and abs(mark - entry) / entry < 0.002:
            continue
        try:
            candles = fetch_candles(symbol)
        except Exception as exc:
            logger.info("venue spot patrol klines %s %s: %s", venue, symbol, exc)
            continue
        if not candles:
            continue
        price = float(candles[-1].close or mark)
        pnl_pct = (price - entry) / entry * 100.0

        if pnl_pct <= -float(sl):
            sell = SellSignal(
                symbol=symbol,
                market=Market.SPOT,
                alert_type="SELL_STOP_LOSS",
                level=AlertLevel.A,
                score=ScoreBreakdown(),
                price=price,
                reason=f"venue hard stop {pnl_pct:.2f}% <= -{sl}% ({source or 'cost'})",
                signal_time=now,
                hard_rule=True,
                close_pct=100.0,
            )
            hits.append(
                VenueStopHit(venue=venue, position=pos, sell=sell, pnl_pct=pnl_pct)
            )
            continue

        try:
            sig = sell_detector.check(
                symbol,
                candles,
                {
                    "entry_price": entry,
                    "entry_cost_usdt": float(pos.get("entry_cost_usdt") or entry * qty),
                    "peak_price": float(pos.get("peak_price") or max(entry, price)),
                    "quantity": qty,
                    "entry_time": str(pos.get("entry_time") or now.isoformat()),
                },
                now,
                interval_minutes=15,
            )
        except Exception as exc:
            logger.info("venue spot sell_detector %s %s: %s", venue, symbol, exc)
            continue
        if not sig or not sig.hard_rule:
            continue
        if str(sig.alert_type) not in (
            "SELL_STOP_LOSS",
            "SELL_TRAILING_STOP",
            "SELL_TIME_STOP",
            "SELL_STAGNANT",
        ):
            continue
        hits.append(VenueStopHit(venue=venue, position=pos, sell=sig, pnl_pct=pnl_pct))
    return hits
