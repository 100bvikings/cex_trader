"""多交易所适配层。"""

from exchanges.factory import build_market_clients, build_trading_clients
from exchanges.registry import list_venue_descriptors
from exchanges.router import ExchangeRouter, RouteDecision, VenueAvailability
from exchanges.types import ExchangeId, Instrument, MarketKind, Quote

__all__ = [
    "ExchangeId",
    "MarketKind",
    "Instrument",
    "Quote",
    "ExchangeRouter",
    "RouteDecision",
    "VenueAvailability",
    "build_market_clients",
    "build_trading_clients",
    "list_venue_descriptors",
]
