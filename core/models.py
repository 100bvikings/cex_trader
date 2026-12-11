"""核心数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class Market(str, Enum):
    SPOT = "spot"
    USDT_M = "usdt_m"


class AlertLevel(str, Enum):
    S = "S"
    A = "A"
    B = "B"
    C = "C"


@dataclass
class Candle:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int
    quote_volume: float
    trades: int
    taker_buy_volume: float
    taker_buy_quote_volume: float

    @classmethod
    def from_kline(cls, k: list[Any]) -> Candle:
        return cls(
            open_time=int(k[0]),
            open=float(k[1]),
            high=float(k[2]),
            low=float(k[3]),
            close=float(k[4]),
            volume=float(k[5]),
            close_time=int(k[6]),
            quote_volume=float(k[7]),
            trades=int(k[8]),
            taker_buy_volume=float(k[9]),
            taker_buy_quote_volume=float(k[10]),
        )


@dataclass
class PumpMetrics:
    change_1m_pct: float = 0.0
    change_5m_pct: float = 0.0
    change_15m_pct: float = 0.0
    change_1h_pct: float = 0.0
    change_4h_pct: float = 0.0
    change_24h_pct: float = 0.0
    volume_ratio_5m: float = 0.0
    volume_ratio_15m: float = 0.0
    last_price: float = 0.0
    quote_volume_24h: float = 0.0
    high_24h: float = 0.0
    low_24h: float = 0.0
    triggered_windows: list[str] = field(default_factory=list)


@dataclass
class ScoreBreakdown:
    momentum: float = 0.0
    volume_price: float = 0.0
    technical: float = 0.0
    chip_leverage: float = 0.0
    catalyst: float = 0.0
    flow: float = 0.0
    penalties: float = 0.0
    total: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "momentum": self.momentum,
            "volume_price": self.volume_price,
            "technical": self.technical,
            "chip_leverage": self.chip_leverage,
            "catalyst": self.catalyst,
            "flow": self.flow,
            "penalties": self.penalties,
            "total": self.total,
            "details": self.details,
        }


@dataclass
class AlertSignal:
    symbol: str
    market: Market
    alert_type: str
    level: AlertLevel
    score: ScoreBreakdown
    price: float
    metrics: PumpMetrics
    signal_time: datetime
    message: str = ""
    patterns: list[str] = field(default_factory=list)
    """执行所（跨所聚合后择优）；开平仓绑定此所。"""
    exchange: str = "binance"
    """同段时间观察到有交易对的所列表（供告警中心展示）。"""
    venues_seen: list[str] = field(default_factory=list)
    """信号源 id：binance_market / upbit_listing / …（见 core.signal_sources）。"""
    signal_source: str = ""

    def should_notify(self, levels: list[str]) -> bool:
        return self.level.value in levels
