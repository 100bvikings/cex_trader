#!/usr/bin/env python3
"""TradFi 股票永续识别与开仓门禁。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.market_sectors import filter_rows_by_tab, is_stock_symbol
from core.tradfi_stocks import (
    count_open_stock_positions,
    is_stock_perp,
    parse_stock_perps_from_exchange_info,
    set_stock_perp_symbols,
    stock_open_gate,
)


CFG = {
    "trading": {
        "futures_paper": {
            "max_open_positions": 5,
            "stock_perps": {
                "enabled": True,
                "min_score": 88,
                "min_quote_volume_24h": 30_000_000,
                "size_mult": 0.4,
                "allow_technical": True,
                "allow_scalp": False,
                "allow_alert_follow": False,
                "allow_exhaustion": False,
            }
        }
    }
}


def test_seed_classify() -> None:
    set_stock_perp_symbols([])  # 强制回退种子
    assert is_stock_perp("AAPLUSDT")
    assert is_stock_perp("TSLAUSDT")
    assert is_stock_symbol("NVDAUSDT")
    assert not is_stock_perp("BTCUSDT")
    assert not is_stock_perp("ETHUSDT")


def test_parse_exchange_info() -> None:
    payload = {
        "symbols": [
            {
                "symbol": "AAPLUSDT",
                "status": "TRADING",
                "quoteAsset": "USDT",
                "contractType": "TRADIFI_PERPETUAL",
                "underlyingType": "EQUITY",
            },
            {
                "symbol": "XAUUSDT",
                "status": "TRADING",
                "quoteAsset": "USDT",
                "contractType": "TRADIFI_PERPETUAL",
                "underlyingType": "COMMODITY",
            },
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "quoteAsset": "USDT",
                "contractType": "PERPETUAL",
                "underlyingType": "COIN",
            },
            {
                "symbol": "DEADUSDT",
                "status": "BREAK",
                "quoteAsset": "USDT",
                "contractType": "TRADIFI_PERPETUAL",
                "underlyingType": "EQUITY",
            },
        ]
    }
    syms = parse_stock_perps_from_exchange_info(payload)
    assert syms == {"AAPLUSDT"}


def test_filter_stock_tab() -> None:
    set_stock_perp_symbols({"AAPLUSDT", "MSFTUSDT"})
    rows = [
        {"symbol": "AAPLUSDT", "change_24h_pct": 1},
        {"symbol": "BTCUSDT", "change_24h_pct": 2},
        {"symbol": "MSFTUSDT", "change_24h_pct": 3},
    ]
    out = filter_rows_by_tab(rows, "stock")
    assert {r["symbol"] for r in out} == {"AAPLUSDT", "MSFTUSDT"}
    assert filter_rows_by_tab(rows, "股票") == out


def test_stock_open_gate_strict() -> None:
    set_stock_perp_symbols({"AAPLUSDT"})
    ok, reason, mult = stock_open_gate(
        "AAPLUSDT",
        config=CFG,
        alert_type="PUMP_USDT_M",
        score=95,
        quote_volume_24h=50_000_000,
    )
    assert not ok and "泵" in reason

    ok, reason, mult = stock_open_gate(
        "AAPLUSDT",
        config=CFG,
        alert_type="FUT_SCALP_REBOUND",
        score=95,
        quote_volume_24h=50_000_000,
    )
    assert not ok and "scalp" in reason.lower()

    ok, reason, mult = stock_open_gate(
        "AAPLUSDT",
        config=CFG,
        alert_type="FUT_TECH_LONG",
        score=80,
        quote_volume_24h=50_000_000,
    )
    assert not ok and "分数" in reason

    ok, reason, mult = stock_open_gate(
        "AAPLUSDT",
        config=CFG,
        alert_type="FUT_TECH_LONG",
        score=90,
        quote_volume_24h=1_000_000,
    )
    assert not ok and "成交额" in reason

    # 默认与加密共用总仓位，不再单独因股票仓位数拒绝
    ok, reason, mult = stock_open_gate(
        "AAPLUSDT",
        config=CFG,
        alert_type="FUT_TECH_LONG",
        score=90,
        quote_volume_24h=50_000_000,
        open_stock_count=4,
    )
    assert ok and reason == "" and abs(mult - 0.4) < 1e-9

    # 旧配置显式单独限额时仍生效
    legacy = {
        "trading": {
            "futures_paper": {
                "max_open_positions": 5,
                "stock_perps": {**CFG["trading"]["futures_paper"]["stock_perps"], "max_open_positions": 2},
            }
        }
    }
    ok, reason, mult = stock_open_gate(
        "AAPLUSDT",
        config=legacy,
        alert_type="FUT_TECH_LONG",
        score=90,
        quote_volume_24h=50_000_000,
        open_stock_count=2,
    )
    assert not ok and "仓位" in reason

    ok, reason, mult = stock_open_gate(
        "BTCUSDT",
        config=CFG,
        alert_type="PUMP_USDT_M",
        score=10,
    )
    assert ok and mult == 1.0


def test_manual_and_count() -> None:
    set_stock_perp_symbols({"AAPLUSDT"})
    ok, _, mult = stock_open_gate(
        "AAPLUSDT",
        config=CFG,
        alert_type="MANUAL_OPEN",
        open_stock_count=0,
    )
    assert ok and mult >= 0.05
    n = count_open_stock_positions(
        [SimpleNamespace(symbol="AAPLUSDT"), SimpleNamespace(symbol="BTCUSDT")]
    )
    assert n == 1


if __name__ == "__main__":
    test_seed_classify()
    test_parse_exchange_info()
    test_filter_stock_tab()
    test_stock_open_gate_strict()
    test_manual_and_count()
    print("ok")
