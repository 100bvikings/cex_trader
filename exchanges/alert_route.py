"""告警跨所聚合 → 择优定执行所。

同一 symbol/market/alert_type 在冷却窗内只发一条告警（AlertManager 已按此 key 去重）。
发出时在有交易对的所里择优（best ask / preference），告警与后续开平仓都绑定该所。
"""

from __future__ import annotations

import logging
from typing import Any

from exchanges.router import ExchangeRouter, RouteDecision
from exchanges.types import ExchangeId, MarketKind

logger = logging.getLogger(__name__)


def market_kind_from_str(market: str) -> MarketKind:
    return MarketKind.USDT_M if market in ("usdt_m", "USDT_M") else MarketKind.SPOT


def base_from_symbol(symbol: str) -> str:
    s = symbol.upper().strip()
    for suf in ("USDT", "BUSD", "USD"):
        if s.endswith(suf) and len(s) > len(suf):
            return s[: -len(suf)]
    return s


def resolve_alert_venue(
    router: ExchangeRouter | None,
    *,
    symbol: str,
    market: str,
) -> RouteDecision | None:
    """为告警选择执行所；无 router 时返回 None（调用方回退币安）。"""
    if router is None:
        return None
    kind = market_kind_from_str(market)
    base = base_from_symbol(symbol)
    try:
        return router.pick_entry(base, kind)
    except Exception as exc:
        logger.warning("resolve_alert_venue %s %s failed: %s", symbol, market, exc)
        return None


def venues_seen_for(
    router: ExchangeRouter | None,
    *,
    symbol: str,
    market: str,
) -> list[str]:
    if router is None:
        return []
    kind = market_kind_from_str(market)
    base = base_from_symbol(symbol)
    try:
        return [e.value for e in router.venues_with(base, kind)]
    except Exception:
        return []


def attach_venue_to_signal(
    signal: Any,
    router: ExchangeRouter | None,
) -> RouteDecision | None:
    """写入 signal.exchange / signal.venues_seen，并可用择优价覆盖 price。"""
    route = resolve_alert_venue(
        router, symbol=signal.symbol, market=signal.market.value
    )
    seen = venues_seen_for(
        router, symbol=signal.symbol, market=signal.market.value
    )
    if hasattr(signal, "venues_seen"):
        signal.venues_seen = seen
    else:
        setattr(signal, "venues_seen", seen)

    if route is None:
        setattr(signal, "exchange", ExchangeId.BINANCE.value)
        return None

    setattr(signal, "exchange", route.exchange.value)
    if route.quote.buy_price > 0:
        signal.price = float(route.quote.buy_price)
    score = getattr(signal, "score", None)
    if score is not None and hasattr(score, "details"):
        details = score.details if isinstance(score.details, dict) else {}
        details["venue"] = route.exchange.value
        details["venue_reason"] = route.reason
        details["venue_native"] = route.quote.native_symbol
        details["venues_seen"] = seen
        score.details = details
    return route
