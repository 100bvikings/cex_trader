"""OKX fills → 现货成本重建。"""

from __future__ import annotations

from exchanges.okx_costs import spot_basis_from_okx_fills


def test_basis_buy_sell_average() -> None:
    fills = [
        {
            "instType": "SPOT",
            "instId": "ETH-USDT",
            "side": "buy",
            "fillPx": "2000",
            "fillSz": "1",
            "fee": "-0.001",
            "feeCcy": "ETH",
            "fillTime": "1700000000000",
            "billId": "1",
        },
        {
            "instType": "SPOT",
            "instId": "ETH-USDT",
            "side": "buy",
            "fillPx": "3000",
            "fillSz": "1",
            "fee": "0",
            "feeCcy": "USDT",
            "fillTime": "1700001000000",
            "billId": "2",
        },
        {
            "instType": "SPOT",
            "instId": "ETH-USDT",
            "side": "sell",
            "fillPx": "3500",
            "fillSz": "0.5",
            "fee": "-1",
            "feeCcy": "USDT",
            "fillTime": "1700002000000",
            "billId": "3",
        },
    ]
    basis = spot_basis_from_okx_fills(fills)
    assert "ETHUSDT" in basis
    # buy1 net qty 0.999, cost 2000; buy2 qty+1 cost+3000 → qty 1.999 cost 5000
    # sell 0.5 @ avg → qty 1.499 cost = avg*1.499
    qty_after_buys = 0.999 + 1.0
    cost_after_buys = 2000.0 + 3000.0
    avg = cost_after_buys / qty_after_buys
    expect_qty = qty_after_buys - 0.5
    expect_cost = avg * expect_qty
    assert abs(basis["ETHUSDT"]["entry_price"] - (expect_cost / expect_qty)) < 1e-9
    assert abs(basis["ETHUSDT"]["entry_cost_usdt"] - expect_cost) < 1e-6
    assert basis["ETHUSDT"]["peak_price"] == 3000.0


def test_empty_and_non_usdt_ignored() -> None:
    assert spot_basis_from_okx_fills([]) == {}
    fills = [
        {
            "instType": "SPOT",
            "instId": "BTC-ETH",
            "side": "buy",
            "fillPx": "10",
            "fillSz": "1",
            "fillTime": "1",
        }
    ]
    assert spot_basis_from_okx_fills(fills) == {}


if __name__ == "__main__":
    test_basis_buy_sell_average()
    test_empty_and_non_usdt_ignored()
    print("ok")
