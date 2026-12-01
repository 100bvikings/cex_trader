#!/usr/bin/env python3
"""币安订单 fills / userTrades 手续费解析自测。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from trading.exchange_fees import (
    parse_futures_order_with_trades,
    parse_futures_user_trades,
    parse_spot_order_fills,
)


def test_spot_buy_base_fee() -> None:
    order = {
        "symbol": "BTCUSDT",
        "cummulativeQuoteQty": "100.0",
        "fills": [
            {
                "price": "100000",
                "qty": "0.001",
                "commission": "0.000001",
                "commissionAsset": "BTC",
            }
        ],
    }
    fill = parse_spot_order_fills(order)
    assert abs(fill.gross_qty - 0.001) < 1e-12
    assert abs(fill.net_qty - 0.000999) < 1e-12
    assert abs(fill.fee_usdt - 0.1) < 1e-9  # 0.000001 * 100000
    assert fill.fee_cash_usdt == 0.0  # base 扣费，平仓不再扣


def test_spot_sell_usdt_fee() -> None:
    order = {
        "symbol": "ETHUSDT",
        "cummulativeQuoteQty": "200.0",
        "fills": [
            {
                "price": "2000",
                "qty": "0.1",
                "commission": "0.2",
                "commissionAsset": "USDT",
            }
        ],
    }
    fill = parse_spot_order_fills(order)
    assert abs(fill.fee_usdt - 0.2) < 1e-12
    assert abs(fill.fee_cash_usdt - 0.2) < 1e-12
    assert abs(fill.net_qty - 0.1) < 1e-12


def test_spot_bnb_fee() -> None:
    order = {
        "symbol": "SOLUSDT",
        "cummulativeQuoteQty": "50",
        "fills": [
            {
                "price": "100",
                "qty": "0.5",
                "commission": "0.001",
                "commissionAsset": "BNB",
            }
        ],
    }
    fill = parse_spot_order_fills(order, bnb_usdt=600.0)
    assert abs(fill.fee_usdt - 0.6) < 1e-12
    assert abs(fill.fee_cash_usdt - 0.6) < 1e-12


def test_futures_user_trades() -> None:
    trades = [
        {
            "symbol": "BTCUSDT",
            "price": "50000",
            "qty": "0.01",
            "commission": "0.2",
            "commissionAsset": "USDT",
        },
        {
            "symbol": "BTCUSDT",
            "price": "50000",
            "qty": "0.01",
            "commission": "0.2",
            "commissionAsset": "USDT",
        },
    ]
    parsed = parse_futures_user_trades(trades, symbol="BTCUSDT")
    assert abs(parsed.qty - 0.02) < 1e-12
    assert abs(parsed.avg_price - 50000) < 1e-9
    assert abs(parsed.fee_usdt - 0.4) < 1e-12


def test_futures_order_fetches_trades() -> None:
    order = {
        "symbol": "BTCUSDT",
        "orderId": 42,
        "executedQty": "0.02",
        "avgPrice": "50000",
    }

    def fetch(_sym: str, _oid: Any) -> list[dict]:
        return [
            {
                "price": "50000",
                "qty": "0.02",
                "commission": "0.35",
                "commissionAsset": "USDT",
            }
        ]

    parsed = parse_futures_order_with_trades(order, fetch_trades=fetch)
    assert abs(parsed.fee_usdt - 0.35) < 1e-12
    assert abs(parsed.qty - 0.02) < 1e-12


def main() -> None:
    test_spot_buy_base_fee()
    test_spot_sell_usdt_fee()
    test_spot_bnb_fee()
    test_futures_user_trades()
    test_futures_order_fetches_trades()
    print("test_exchange_fees: OK")


if __name__ == "__main__":
    main()
