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
    import api.venue_portfolio as vp

    original = vm.get_venue_ticker
    vp._VENUE_PEAK_MARK.clear()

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
        # 无 open24h 时种子现价 → 盈亏为 0，但应有合法 entry_time
        assert positions[0]["entry_price"] == 50_000.0
        assert positions[0]["pnl_usdt"] == 0.0
        assert positions[0]["pnl_pct"] == 0.0
        assert positions[0]["entry_time"]
        assert "Invalid" not in str(positions[0]["entry_time"])
    finally:
        vm.get_venue_ticker = original  # type: ignore[assignment]


def test_open_positions_okx_avg_cost_and_upl() -> None:
    """OKX openAvgPx / spotUpl 应驱动浮动盈亏，而不是硬编码 0。"""
    import api.venue_market as vm
    import api.venue_portfolio as vp

    vp._VENUE_PEAK_MARK.clear()
    original = vm.get_venue_ticker
    calls = {"n": 0}

    def fake_ticker(config, *, venue, symbol, market="spot"):
        calls["n"] += 1
        return {
            "symbol": symbol,
            "price": 3500.0,
            "open_24h": 3200.0,
            "high_24h": 3600.0,
        }

    vm.get_venue_ticker = fake_ticker  # type: ignore[assignment]
    try:
        account = {
            "connected": True,
            "balances": [
                {
                    "asset": "ETH",
                    "free": 2.0,
                    "locked": 0.0,
                    "total": 2.0,
                    "value_usdt": 7000.0,  # mark 3500
                    "avg_entry_price": 3000.0,
                    "spot_upl_usdt": 1000.0,
                    "spot_upl_ratio": 1000.0 / 6000.0,
                }
            ],
        }
        positions = build_venue_open_positions({}, venue="okx", account_row=account)
        assert len(positions) == 1
        p = positions[0]
        assert p["symbol"] == "ETHUSDT"
        assert p["entry_price"] == 3000.0
        assert abs(p["pnl_usdt"] - 1000.0) < 1e-6
        assert abs(p["pnl_pct"] - (1000 / 6000 * 100)) < 0.01
        assert p["mark_price"] == 3500.0
        assert p["peak_price"] >= 3500.0
        assert p["entry_time"]
        # 已有 eqUsd + openAvgPx：不再逐币打 ticker（避免 OKX 429）
        assert calls["n"] == 0
    finally:
        vm.get_venue_ticker = original  # type: ignore[assignment]


def test_holdings_open_positions_count_and_dust_filter() -> None:
    """粉尘不计持仓数；有估值的非稳定币计入 open_positions。"""
    account = {
        "connected": True,
        "demo": True,
        "equity_usdt": 10_000.0,
        "spot_usdt": 8_000.0,
        "futures_usdt": 0,
        "balances": [
            {"asset": "USDT", "free": 8000.0, "locked": 0.0, "total": 8000.0, "value_usdt": 8000.0},
            {
                "asset": "ALGO",
                "free": 1000.0,
                "locked": 0.0,
                "total": 1000.0,
                "value_usdt": 1500.0,
                "avg_entry_price": 1.2,
            },
            {
                "asset": "PEPE",
                "free": 1.0,
                "locked": 0.0,
                "total": 1.0,
                "value_usdt": 0.004,
            },
        ],
    }
    out = build_venue_holdings({}, venue="okx", account_row=account)
    assert out["positions_value_usdt"] == 1500.0
    assert out["open_positions"] == 1
    syms = {h["symbol"] for h in out["holdings"]}
    assert "ALGOUSDT" in syms
    assert "PEPEUSDT" not in syms  # round(0.004,2)=0 → 过滤



def test_open_positions_open24h_fallback() -> None:
    """无交易所成本时，用 24h 开盘价估算浮动/峰值盈亏。"""
    import api.venue_market as vm
    import api.venue_portfolio as vp

    vp._VENUE_PEAK_MARK.clear()
    original = vm.get_venue_ticker

    def fake_ticker(config, *, venue, symbol, market="spot"):
        if symbol.upper() == "OKBUSDT":
            return {
                "symbol": symbol,
                "price": 55.0,
                "open_24h": 50.0,
                "high_24h": 56.0,
                "low_24h": 48.0,
                "change_24h_pct": 10.0,
            }
        return None

    vm.get_venue_ticker = fake_ticker  # type: ignore[assignment]
    try:
        account = {
            "connected": True,
            "balances": [
                {"asset": "OKB", "free": 2.0, "locked": 0.0, "total": 2.0},
            ],
        }
        persisted: dict = {}
        positions = build_venue_open_positions(
            {}, venue="okx", account_row=account, persisted_basis=persisted
        )
        assert len(positions) == 1
        p = positions[0]
        assert p["entry_price"] == 50.0
        assert abs(p["pnl_pct"] - 10.0) < 1e-6
        assert p["peak_price"] >= 56.0
        assert p["entry_time"]
        assert p["cost_source"] == "open24h"
        assert "OKBUSDT" in persisted
        assert persisted["OKBUSDT"]["entry_price"] == 50.0
    finally:
        vm.get_venue_ticker = original  # type: ignore[assignment]


def test_open_positions_trade_basis_fallback() -> None:
    """无 OKX 成本时，用 venue 成交加权成本估算盈亏。"""
    import api.venue_market as vm
    import api.venue_portfolio as vp

    vp._VENUE_PEAK_MARK.clear()
    original = vm.get_venue_ticker

    def fake_ticker(config, *, venue, symbol, market="spot"):
        return {
            "symbol": symbol,
            "price": 60_000.0,
            "open_24h": 58_000.0,
            "high_24h": 61_000.0,
        }

    vm.get_venue_ticker = fake_ticker  # type: ignore[assignment]
    try:
        account = {
            "connected": True,
            "balances": [
                {
                    "asset": "BTC",
                    "free": 0.1,
                    "locked": 0.0,
                    "total": 0.1,
                    "value_usdt": 6000.0,  # mark 60000
                }
            ],
        }
        basis = {
            "BTCUSDT": {
                "entry_price": 50_000.0,
                "entry_cost_usdt": 5_000.0,
                "peak_price": 55_000.0,
                "entry_time": "2026-01-01T00:00:00Z",
                "source": "trades",
            }
        }
        positions = build_venue_open_positions(
            {"trading": {"paper": {"fee_rate": 0.0}}},
            venue="bitget",
            account_row=account,
            trade_basis=basis,
        )
        assert len(positions) == 1
        p = positions[0]
        assert p["entry_price"] == 50_000.0
        assert p["entry_cost_usdt"] == 5_000.0  # 50000 * 0.1
        assert abs(p["pnl_usdt"] - 1000.0) < 1e-6
        assert abs(p["pnl_pct"] - 20.0) < 1e-6
        assert p["peak_price"] >= 60_000.0  # mark 抬高峰值
        assert p["entry_time"] == "2026-01-01T00:00:00Z"
    finally:
        vm.get_venue_ticker = original  # type: ignore[assignment]


def test_load_venue_spot_trade_basis() -> None:
    import sqlite3

    from api.venue_portfolio import load_venue_spot_trade_basis

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE trade_records (
            id INTEGER PRIMARY KEY,
            symbol TEXT, side TEXT, price REAL, quantity REAL, cost_usdt REAL,
            signal_time TEXT, exchange TEXT, market TEXT, mode TEXT
        )
        """
    )
    conn.executemany(
        """
        INSERT INTO trade_records
        (symbol, side, price, quantity, cost_usdt, signal_time, exchange, market, mode)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            ("ETHUSDT", "buy", 2000.0, 1.0, 2000.0, "2026-01-01T00:00:00Z", "okx", "spot", "venue"),
            ("ETHUSDT", "buy", 3000.0, 1.0, 3000.0, "2026-01-02T00:00:00Z", "okx", "spot", "venue"),
            ("ETHUSDT", "sell", 3500.0, 0.5, 1750.0, "2026-01-03T00:00:00Z", "okx", "spot", "venue"),
            ("BTCUSDT", "buy", 100.0, 1.0, 100.0, "2026-01-01T00:00:00Z", "bitget", "spot", "venue"),
            ("ETHUSDT", "buy", 1.0, 1.0, 1.0, "2026-01-01T00:00:00Z", "okx", "spot", "paper"),
        ],
    )
    basis = load_venue_spot_trade_basis(conn, venue="okx")
    assert "ETHUSDT" in basis
    assert "BTCUSDT" not in basis
    # 加权：两笔买入 (2000+3000)/(1+1)=2500；卖出不进成本桶
    assert abs(basis["ETHUSDT"]["entry_price"] - 2500.0) < 1e-9
    assert basis["ETHUSDT"]["peak_price"] == 3000.0
    assert basis["ETHUSDT"]["entry_time"] == "2026-01-01T00:00:00Z"
    conn.close()


if __name__ == "__main__":
    test_usd_is_stable_cash()
    test_holdings_prices_and_weights()
    test_open_positions_exclude_usd()
    test_open_positions_okx_avg_cost_and_upl()
    test_open_positions_open24h_fallback()
    test_open_positions_trade_basis_fallback()
    test_load_venue_spot_trade_basis()
    print("ok")
