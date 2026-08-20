"""交易模型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from core.models import AlertLevel, PumpMetrics, ScoreBreakdown


@dataclass
class TradeSignal:
    symbol: str
    market: str
    side: str  # buy / sell
    price: float
    alert_type: str
    alert_level: AlertLevel
    score: ScoreBreakdown
    signal_time: datetime
    reason: str = ""
    metrics: PumpMetrics | None = None
    quote_volume_24h: float | None = None
    prior_alert_chg_4h: float | None = None
    prior_alert_hours_ago: float | None = None


@dataclass
class TradeRecord:
    id: int | None
    symbol: str
    side: str
    price: float
    quantity: float
    cost_usdt: float
    balance_after: float
    position_id: int | None = None
    pnl_usdt: float | None = None
    pnl_pct: float | None = None
    order_no: str | None = None
    fee_usdt: float | None = None


@dataclass
class Position:
    id: int
    symbol: str
    entry_price: float
    entry_cost_usdt: float
    quantity: float
    peak_price: float
    entry_time: datetime
