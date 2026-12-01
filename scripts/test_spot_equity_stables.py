"""Spot equity treats USDC as cash-equivalent."""

from __future__ import annotations

from trading.exchange_balances import USD_STABLE_ASSETS


def test_usdc_is_stable() -> None:
    assert "USDT" in USD_STABLE_ASSETS
    assert "USDC" in USD_STABLE_ASSETS


if __name__ == "__main__":
    test_usdc_is_stable()
    print("ok")
