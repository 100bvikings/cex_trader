#!/usr/bin/env python3
"""总览 holdings：USDT-M=可用现金，持仓=保证金权益，权重合计≈100%。"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.portfolio import build_portfolio


def _mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE positions (
          id INTEGER PRIMARY KEY,
          symbol TEXT, market TEXT, status TEXT, run_id TEXT,
          entry_price REAL, entry_cost_usdt REAL, quantity REAL,
          margin_usdt REAL, position_side TEXT,
          peak_price REAL, trough_price REAL, entry_time TEXT,
          funding_paid_usdt REAL
        );
        CREATE TABLE account_snapshots (
          id INTEGER PRIMARY KEY,
          run_id TEXT, wallet TEXT, balance_usdt REAL, event TEXT, timestamp TEXT
        );
        CREATE TABLE market_snapshots (
          symbol TEXT, market TEXT, price REAL, exchange TEXT
        );
        """
    )
    return conn


def test_paper_cash_and_position_weights() -> None:
    conn = _mem_db()
    conn.execute(
        "INSERT INTO account_snapshots(run_id,wallet,balance_usdt,event,timestamp) VALUES (?,?,?,?,?)",
        ("live", "usdt_m", 3000.0, "seed", "2026-01-01T00:00:00+00:00"),
    )
    conn.execute(
        """INSERT INTO positions(
             symbol,market,status,run_id,entry_price,entry_cost_usdt,quantity,margin_usdt,position_side,peak_price,entry_time
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            "OGUSDT",
            "usdt_m",
            "open",
            "live",
            10.0,
            200.0,
            100.0,
            200.0,
            "LONG",
            10.0,
            "2026-01-01T00:00:00+00:00",
        ),
    )
    conn.commit()
    # mark = entry → pnl 0；权益 = 3000 现金 + 200 保证金
    with patch("api.portfolio.resolve_mark_prices", return_value={"OGUSDT": 10.0}):
        port = build_portfolio(
            conn,
            rest=None,
            run_id="live",
            config={"trading": {"mode": "paper"}},
        )
    assert abs(port["futures_equity_usdt"] - 3200.0) < 1e-6
    by = {h["symbol"]: h for h in port["holdings"]}
    assert "USDT-M" in by and "OGUSDT" in by
    assert abs(by["USDT-M"]["value_usdt"] - 3000.0) < 1e-6
    assert abs(by["OGUSDT"]["value_usdt"] - 200.0) < 1e-6
    assert abs(by["OGUSDT"]["quantity"] - 100.0) < 1e-6
    assert abs(by["OGUSDT"]["notional_usdt"] - 1000.0) < 1e-6
    wsum = sum(h["weight_pct"] for h in port["holdings"])
    assert 99.0 <= wsum <= 101.0
    # 总资产不等于「USDT-M 行 + 误把名义当权益」
    assert abs(port["total_usdt"] - (by["USDT-M"]["value_usdt"] + by["OGUSDT"]["value_usdt"])) < 1e-6


def test_exchange_mode_uses_margin_equity_not_notional() -> None:
    conn = _mem_db()
    cfg = {"trading": {"mode": "binance_demo"}}
    exch_rows = [
        {
            "symbol": "OGUSDT",
            "market": "usdt_m",
            "quantity": 0.02,
            "mark_price": 12.5,
            "entry_price": 12.0,
            "value_usdt": 0.25,  # 名义极小
            "margin_usdt": 200.0,
            "pnl_usdt": -5.0,
            "pnl_pct": -2.5,
            "entry_cost_usdt": 200.0,
            "position_side": "LONG",
            "leverage": 5,
        },
        {
            "symbol": "BTCUSDT",
            "market": "usdt_m",
            "quantity": 0.01,
            "mark_price": 100000.0,
            "entry_price": 99000.0,
            "value_usdt": 1000.0,
            "margin_usdt": 200.0,
            "pnl_usdt": 10.0,
            "pnl_pct": 5.0,
            "entry_cost_usdt": 200.0,
            "position_side": "LONG",
            "leverage": 5,
        },
    ]
    with (
        patch("api.portfolio.is_exchange_execution", return_value=True),
        patch("api.exchange_positions.list_exchange_open_positions", return_value=exch_rows),
        patch("trading.exchange_balances.fetch_futures_account_equity", return_value=4496.0),
    ):
        port = build_portfolio(
            conn,
            rest=None,
            run_id="live",
            futures_cash_override=4091.0,
            config=cfg,
        )
    assert abs(port["total_usdt"] - 4496.0) < 1e-6
    by = {h["symbol"]: h for h in port["holdings"]}
    # 持仓权益 = margin + pnl，而不是名义
    assert abs(by["OGUSDT"]["value_usdt"] - 195.0) < 1e-6
    assert abs(by["BTCUSDT"]["value_usdt"] - 210.0) < 1e-6
    assert abs(by["OGUSDT"]["quantity"] - 0.02) < 1e-9
    assert abs(by["USDT-M"]["value_usdt"] + by["OGUSDT"]["value_usdt"] + by["BTCUSDT"]["value_usdt"] - 4496.0) < 1.0


if __name__ == "__main__":
    test_paper_cash_and_position_weights()
    test_exchange_mode_uses_margin_equity_not_notional()
    print("ok")
