"""OKX/Bitget 总览 holdings 计价与持仓排除稳定币（含 USD）。"""

from __future__ import annotations

from api.venue_portfolio import (
    build_venue_holdings,
    build_venue_open_positions,
    is_cash_asset,
)
from trading.exchange_balances import USD_STABLE_ASSETS


def test_usd_is_stable_cash() -> None:
    assert "USD" in USD_STABLE_ASSETS
    assert is_cash_asset("USD")
    assert is_cash_asset("USDT")
    assert is_cash_asset("usdc")
    assert not is_cash_asset("BTC")


def test_holdings_prices_and_weights() -> None:
    # enrich uses get_venue_ticker for non-stables without value_usdt
    import api.venue_market as vm

    def fake_ticker(config, *, venue, symbol, market="spot"):
        prices = {"BTCUSDT": 100_000.0, "ETHUSDT": 3_000.0}
        px = prices.get(symbol.upper())
        if not px:
            return None
        return {"symbol": symbol, "price": px}

    original = vm.get_venue_ticker
    vm.get_venue_ticker = fake_ticker  # type: ignore[assignment]
    try:
        account = {
            "connected": True,
            "demo": True,
            "equity_usdt": 0,  # Bitget 常只报 USDT；应由标价合计覆盖
            "spot_usdt": 500.0,
            "futures_usdt": 0,
            "balances": [
                {"asset": "USDT", "free": 500.0, "locked": 0.0, "total": 500.0},
                {"asset": "USD", "free": 200.0, "locked": 0.0, "total": 200.0},
                {"asset": "BTC", "free": 0.01, "locked": 0.0, "total": 0.01},
                {"asset": "ETH", "free": 1.0, "locked": 0.0, "total": 1.0, "value_usdt": 3000.0},
            ],
        }
        out = build_venue_holdings({}, venue="bitget", account_row=account)
        by_sym = {h["symbol"]: h for h in out["holdings"]}
        assert by_sym["USDT"]["value_usdt"] == 500.0
        assert by_sym["USD"]["value_usdt"] == 200.0
        assert by_sym["BTCUSDT"]["value_usdt"] == 1000.0  # 0.01 * 100000
        assert by_sym["ETHUSDT"]["value_usdt"] == 3000.0
        assert out["cash_usdt"] == 700.0
        assert out["positions_value_usdt"] == 4000.0
        assert out["total_usdt"] == 4700.0
        # weights sum ~100
        w = sum(h["weight_pct"] for h in out["holdings"])
        assert 99.0 <= w <= 101.0
        assert by_sym["BTCUSDT"]["weight_pct"] > 0
        assert by_sym["USD"]["weight_pct"] > 0
    finally:
        vm.get_venue_ticker = original  # type: ignore[assignment]


def test_open_positions_exclude_usd() -> None:
    import api.venue_market as vm

    original = vm.get_venue_ticker

    def fake_ticker(config, *, venue, symbol, market="spot"):
        if symbol.upper() == "BTCUSDT":
            return {"symbol": symbol, "price": 50_000.0}
        if symbol.upper() == "USDUSDT":
            return {"symbol": symbol, "price": 1.0}
        return None

    vm.get_venue_ticker = fake_ticker  # type: ignore[assignment]
    try:
        account = {
            "connected": True,
            "balances": [
                {"asset": "USD", "free": 100.0, "locked": 0.0, "total": 100.0},
                {"asset": "USDT", "free": 50.0, "locked": 0.0, "total": 50.0},
                {"asset": "BTC", "free": 0.1, "locked": 0.0, "total": 0.1},
            ],
        }
        positions = build_venue_open_positions({}, venue="okx", account_row=account)
        assert len(positions) == 1
        assert positions[0]["symbol"] == "BTCUSDT"
        assert positions[0]["value_usdt"] == 5000.0
    finally:
        vm.get_venue_ticker = original  # type: ignore[assignment]


if __name__ == "__main__":
    test_usd_is_stable_cash()
    test_holdings_prices_and_weights()
    test_open_positions_exclude_usd()
    print("ok")
