"""多交易所抽象 / 路由单测 + 公开行情 smoke。"""

from __future__ import annotations

import os

from exchanges import ExchangeId, ExchangeRouter, MarketKind, build_market_clients
from exchanges.factory import _creds_for_venue, build_trading_clients
from exchanges.router import RouteDecision


def test_demo_vs_live_env_keys() -> None:
    """模拟盘读 *_DEMO_*，实盘读无 DEMO 的 key（对齐币安）。"""
    env = {
        "OKX_DEMO_API_KEY": "okx-demo-k",
        "OKX_DEMO_API_SECRET": "okx-demo-s",
        "OKX_DEMO_PASSPHRASE": "okx-demo-p",
        "OKX_API_KEY": "okx-live-k",
        "OKX_API_SECRET": "okx-live-s",
        "OKX_PASSPHRASE": "okx-live-p",
        "BITGET_DEMO_API_KEY": "bg-demo-k",
        "BITGET_DEMO_API_SECRET": "bg-demo-s",
        "BITGET_DEMO_PASSPHRASE": "bg-demo-p",
        "BITGET_API_KEY": "bg-live-k",
        "BITGET_API_SECRET": "bg-live-s",
        "BITGET_PASSPHRASE": "bg-live-p",
    }
    for k, v in env.items():
        os.environ[k] = v
    try:
        demo_okx = _creds_for_venue(
            {},
            demo=True,
            demo_env=("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE"),
            live_env=("OKX_API_KEY", "OKX_API_SECRET", "OKX_PASSPHRASE"),
        )
        assert demo_okx == ("okx-demo-k", "okx-demo-s", "okx-demo-p")

        live_okx = _creds_for_venue(
            {},
            demo=False,
            demo_env=("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE"),
            live_env=("OKX_API_KEY", "OKX_API_SECRET", "OKX_PASSPHRASE"),
        )
        assert live_okx == ("okx-live-k", "okx-live-s", "okx-live-p")

        clients_demo = build_trading_clients(
            {
                "exchanges": {
                    "okx": {"enabled": True, "demo": True},
                    "bitget": {"enabled": True, "demo": True},
                }
            }
        )
        assert ExchangeId.OKX in clients_demo
        assert ExchangeId.BITGET in clients_demo
        assert clients_demo[ExchangeId.OKX].api_key == "okx-demo-k"
        assert clients_demo[ExchangeId.BITGET].api_key == "bg-demo-k"
        assert clients_demo[ExchangeId.OKX].demo is True

        clients_live = build_trading_clients(
            {
                "exchanges": {
                    "okx": {"enabled": True, "demo": False},
                    "bitget": {"enabled": True, "demo": False},
                }
            }
        )
        assert clients_live[ExchangeId.OKX].api_key == "okx-live-k"
        assert clients_live[ExchangeId.BITGET].api_key == "bg-live-k"
        assert clients_live[ExchangeId.OKX].demo is False
    finally:
        for k in env:
            os.environ.pop(k, None)


def test_build_clients_and_availability() -> None:
    cfg = {
        "exchanges": {
            "best_price": True,
            "preference": ["binance", "okx", "bitget"],
            "binance": {"enabled": True},
            "okx": {"enabled": True},
            "bitget": {"enabled": True},
        },
        "binance": {
            "spot_base_url": "https://api.binance.com",
            "futures_base_url": "https://fapi.binance.com",
        },
    }
    markets = build_market_clients(cfg)
    assert ExchangeId.BINANCE in markets
    assert ExchangeId.OKX in markets
    assert ExchangeId.BITGET in markets
    router = ExchangeRouter(markets, best_price=True)

    # BTC：OKX/Bitget 应有现货（币安在部分机房 451，不硬断言）
    avail = router.availability("BTC")
    by_ex = {a.exchange: a for a in avail}
    assert by_ex[ExchangeId.OKX].spot
    assert by_ex[ExchangeId.BITGET].spot

    route = router.pick_entry("BTC", MarketKind.SPOT)
    assert isinstance(route, RouteDecision)
    assert route.quote.buy_price > 0

    # EVAA：Bitget 有现货（币安通常无）→ 多所回退
    evaa = {a.exchange: a for a in router.availability("EVAA")}
    assert evaa[ExchangeId.BITGET].spot
    route_e = router.pick_entry("EVAA", MarketKind.SPOT)
    assert route_e is not None
    assert route_e.exchange == ExchangeId.BITGET


def test_best_price_picks_lowest_ask() -> None:
    class FakeClient:
        def __init__(self, ex: ExchangeId, ask: float):
            self.exchange_id = ex
            self._ask = ask

        def list_instruments(self, market):
            return []

        def has_instrument(self, market, base):
            return True

        def get_quote(self, market, base):
            from exchanges.types import Quote

            return Quote(
                exchange=self.exchange_id,
                market=market,
                base=base,
                native_symbol=f"{base}-X",
                last=self._ask,
                bid=self._ask - 0.1,
                ask=self._ask,
            )

    markets = {
        ExchangeId.BINANCE: FakeClient(ExchangeId.BINANCE, 10.0),
        ExchangeId.OKX: FakeClient(ExchangeId.OKX, 9.5),
        ExchangeId.BITGET: FakeClient(ExchangeId.BITGET, 9.8),
    }
    router = ExchangeRouter(markets, best_price=True)
    d = router.pick_entry("FOO", MarketKind.SPOT)
    assert d is not None
    assert d.exchange == ExchangeId.OKX
    assert d.quote.buy_price == 9.5


if __name__ == "__main__":
    test_demo_vs_live_env_keys()
    test_best_price_picks_lowest_ask()
    test_build_clients_and_availability()
    print("ok")
