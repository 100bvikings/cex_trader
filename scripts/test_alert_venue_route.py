"""告警择优定所单测。"""

from __future__ import annotations

from datetime import datetime, timezone

from core.models import AlertLevel, AlertSignal, Market, PumpMetrics, ScoreBreakdown
from exchanges.alert_route import (
    attach_venue_to_signal,
    base_from_symbol,
    market_kind_from_str,
)
from exchanges.router import ExchangeRouter
from exchanges.types import ExchangeId, MarketKind, Quote


class FakeClient:
    def __init__(self, ex: ExchangeId, ask: float, *, has: bool = True):
        self.exchange_id = ex
        self._ask = ask
        self._has = has

    def list_instruments(self, market):
        return []

    def has_instrument(self, market, base):
        return self._has

    def get_quote(self, market, base):
        if not self._has:
            return None
        return Quote(
            exchange=self.exchange_id,
            market=market,
            base=base,
            native_symbol=f"{base}-X",
            last=self._ask,
            bid=self._ask - 0.1,
            ask=self._ask,
        )


def test_base_and_market() -> None:
    assert base_from_symbol("BTCUSDT") == "BTC"
    assert market_kind_from_str("usdt_m") == MarketKind.USDT_M


def test_attach_picks_best_ask() -> None:
    router = ExchangeRouter(
        {
            ExchangeId.BINANCE: FakeClient(ExchangeId.BINANCE, 10.0),
            ExchangeId.OKX: FakeClient(ExchangeId.OKX, 9.5),
            ExchangeId.BITGET: FakeClient(ExchangeId.BITGET, 9.8),
        },
        best_price=True,
    )
    signal = AlertSignal(
        symbol="BTCUSDT",
        market=Market.SPOT,
        alert_type="PUMP_SPOT",
        level=AlertLevel.S,
        score=ScoreBreakdown(total=90),
        price=10.0,
        metrics=PumpMetrics(),
        signal_time=datetime.now(timezone.utc),
    )
    route = attach_venue_to_signal(signal, router)
    assert route is not None
    assert signal.exchange == "okx"
    assert signal.price == 9.5
    assert set(signal.venues_seen) == {"binance", "okx", "bitget"}
    assert signal.score.details.get("venue") == "okx"


if __name__ == "__main__":
    test_base_and_market()
    test_attach_picks_best_ask()
    print("ok")
