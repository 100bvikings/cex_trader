"""多交易所公共类型。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ExchangeId(str, Enum):
    BINANCE = "binance"
    OKX = "okx"
    BITGET = "bitget"


class MarketKind(str, Enum):
    SPOT = "spot"
    USDT_M = "usdt_m"


@dataclass(frozen=True)
class Instrument:
    exchange: ExchangeId
    market: MarketKind
    """统一基准币，如 BTC / EVAA。"""
    base: str
    """交易所原生交易对 ID，如 BTCUSDT / BTC-USDT / BTCUSDT。"""
    native_symbol: str
    quote: str = "USDT"
    status: str = "trading"
    # 合约：1 张对应的标的数量（OKX ctVal / Bitget sizeMultiplier）
    ct_val: float = 1.0
    min_size: float = 0.0
    size_step: float = 0.0


@dataclass(frozen=True)
class Quote:
    exchange: ExchangeId
    market: MarketKind
    base: str
    native_symbol: str
    last: float
    bid: float = 0.0
    ask: float = 0.0

    @property
    def buy_price(self) -> float:
        """开多/现货买入用 ask，缺省回退 last。"""
        return self.ask if self.ask > 0 else self.last

    @property
    def sell_price(self) -> float:
        return self.bid if self.bid > 0 else self.last
