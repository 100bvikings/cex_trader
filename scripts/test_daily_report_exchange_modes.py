"""Daily report helpers prefer exchange fills."""

from __future__ import annotations

from analysis.daily_report import CLOSE_SIDES, EXCHANGE_TRADE_MODES, OPEN_SIDES


def test_modes() -> None:
    assert "binance_demo" in EXCHANGE_TRADE_MODES
    assert "venue" in EXCHANGE_TRADE_MODES
    assert "paper" not in EXCHANGE_TRADE_MODES
    assert "sell" in CLOSE_SIDES
    assert "close_long" in CLOSE_SIDES
    assert "buy" in OPEN_SIDES
    assert "open_short" in OPEN_SIDES


if __name__ == "__main__":
    test_modes()
    print("ok")
