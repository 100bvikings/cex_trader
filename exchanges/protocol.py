"""交易所适配器协议（行情 + 下单）。"""

from __future__ import annotations

from typing import Protocol

from exchanges.types import ExchangeId, Instrument, MarketKind, Quote


class ExchangeMarketClient(Protocol):
    exchange_id: ExchangeId

    def list_instruments(self, market: MarketKind) -> list[Instrument]: ...

    def get_quote(self, market: MarketKind, base: str) -> Quote | None: ...

    def has_instrument(self, market: MarketKind, base: str) -> bool: ...


class ExchangeTradingClient(Protocol):
    """可选：配置了 API Key 时用于真实/模拟下单。"""

    exchange_id: ExchangeId
    demo: bool

    def place_market_buy(
        self,
        *,
        market: MarketKind,
        base: str,
        quote_usdt: float,
    ) -> dict: ...
