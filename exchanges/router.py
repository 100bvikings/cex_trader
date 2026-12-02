"""多交易所可用性查询 + 开仓择优（买用 ask）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable

from exchanges.protocol import ExchangeMarketClient
from exchanges.types import ExchangeId, MarketKind, Quote

logger = logging.getLogger(__name__)


@dataclass
class VenueAvailability:
    exchange: ExchangeId
    spot: bool
    futures: bool


@dataclass
class RouteDecision:
    exchange: ExchangeId
    market: MarketKind
    quote: Quote
    reason: str


class ExchangeRouter:
    def __init__(
        self,
        markets: dict[ExchangeId, ExchangeMarketClient],
        *,
        preference: list[ExchangeId] | None = None,
        best_price: bool = True,
    ) -> None:
        self.markets = markets
        self.preference = preference or [
            ExchangeId.BINANCE,
            ExchangeId.OKX,
            ExchangeId.BITGET,
        ]
        self.best_price = best_price

    def availability(self, base: str) -> list[VenueAvailability]:
        base_u = base.upper()
        rows: list[VenueAvailability] = []
        for ex in self.preference:
            client = self.markets.get(ex)
            if not client:
                continue
            try:
                spot = client.has_instrument(MarketKind.SPOT, base_u)
            except Exception as exc:
                logger.warning("%s spot instruments failed: %s", ex.value, exc)
                spot = False
            try:
                fut = client.has_instrument(MarketKind.USDT_M, base_u)
            except Exception as exc:
                logger.warning("%s futures instruments failed: %s", ex.value, exc)
                fut = False
            rows.append(VenueAvailability(exchange=ex, spot=spot, futures=fut))
        return rows

    def venues_with(
        self, base: str, market: MarketKind
    ) -> list[ExchangeId]:
        out: list[ExchangeId] = []
        for row in self.availability(base):
            ok = row.spot if market == MarketKind.SPOT else row.futures
            if ok:
                out.append(row.exchange)
        return out

    def pick_entry(
        self,
        base: str,
        market: MarketKind,
        *,
        candidates: Iterable[ExchangeId] | None = None,
    ) -> RouteDecision | None:
        """买入择优：有行情的所里选 ask 最低；关闭 best_price 时按 preference 顺序。"""
        base_u = base.upper()
        cand = list(candidates) if candidates is not None else self.venues_with(base_u, market)
        quotes: list[Quote] = []
        for ex in cand:
            client = self.markets.get(ex)
            if not client:
                continue
            q = client.get_quote(market, base_u)
            if q and q.buy_price > 0:
                quotes.append(q)
        if not quotes:
            return None
        if self.best_price:
            quotes.sort(key=lambda q: q.buy_price)
            chosen = quotes[0]
            reason = f"best ask among {[q.exchange.value for q in quotes]}"
        else:
            # preference 顺序
            order = {ex: i for i, ex in enumerate(self.preference)}
            quotes.sort(key=lambda q: order.get(q.exchange, 99))
            chosen = quotes[0]
            reason = "preference order"
        return RouteDecision(
            exchange=chosen.exchange,
            market=market,
            quote=chosen,
            reason=reason,
        )
