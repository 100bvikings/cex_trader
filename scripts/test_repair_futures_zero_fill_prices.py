"""历史纠错：0 价合约平仓回填。"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from repair_futures_zero_fill_prices import (  # noqa: E402
    heuristic_fill_price,
    recompute_pnl,
    repair_rows,
)


def test_heuristic_stop_uses_trough() -> None:
    px = heuristic_fill_price(
        side="close_long",
        alert_type="FUT_STOP_LOSS",
        entry=0.0387,
        peak=0.0383,
        trough=0.03706,
    )
    assert px == 0.03706


def test_heuristic_tp_uses_peak() -> None:
    px = heuristic_fill_price(
        side="close_long",
        alert_type="FUT_PARTIAL_TAKE_PROFIT",
        entry=0.2596,
        peak=0.2929,
        trough=0.256,
    )
    assert px == 0.2929


def test_recompute_long_pnl() -> None:
    pnl, pct = recompute_pnl(
        side="close_long",
        entry=0.0387,
        exit_px=0.03706,
        qty=29502.0,
        fee=0.0,
        margin_slice=218.68121484,
    )
    # ~ -48 USDT, ~-22% margin — not -1141
    assert -60 < pnl < -40
    assert -30 < pct < -15


def _make_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE positions (
            id INTEGER PRIMARY KEY,
            symbol TEXT,
            entry_price REAL,
            entry_cost_usdt REAL,
            quantity REAL,
            peak_price REAL,
            trough_price REAL,
            position_side TEXT,
            leverage INTEGER,
            margin_usdt REAL
        );
        CREATE TABLE trade_records (
            id INTEGER PRIMARY KEY,
            mode TEXT,
            symbol TEXT,
            market TEXT,
            side TEXT,
            price REAL,
            quantity REAL,
            cost_usdt REAL,
            alert_type TEXT,
            fee_usdt REAL,
            pnl_usdt REAL,
            pnl_pct REAL,
            position_id INTEGER,
            exchange_order_id TEXT,
            signal_time TEXT
        );
        """
    )
    conn.execute(
        """
        INSERT INTO positions
        (id, symbol, entry_price, entry_cost_usdt, quantity, peak_price, trough_price,
         position_side, leverage, margin_usdt)
        VALUES (1, 'SKYAIUSDT', 0.0387, 218.68, 29502, 0.0383, 0.03706, 'LONG', 5, 218.68)
        """
    )
    conn.execute(
        """
        INSERT INTO trade_records
        (id, mode, symbol, market, side, price, quantity, cost_usdt, alert_type,
         fee_usdt, pnl_usdt, pnl_pct, position_id, exchange_order_id, signal_time)
        VALUES
        (1, 'binance_demo', 'SKYAIUSDT', 'usdt_m', 'close_long', 0.0, 29502,
         218.68, 'FUT_STOP_LOSS', 0, -1141.73, -522.0, 1, '531597123', '2026-12-07')
        """
    )
    conn.commit()
    return conn


def test_repair_apply_heuristic() -> None:
    conn = _make_db()
    summary = repair_rows(conn, apply=True, client=None)
    assert summary["repaired"] == 1
    assert summary["heuristic_fills"] == 1
    row = conn.execute(
        "SELECT price, pnl_usdt, pnl_pct FROM trade_records WHERE id=1"
    ).fetchone()
    assert float(row[0]) == 0.03706
    assert -60 < float(row[1]) < -40
    assert abs(float(row[1])) < 200  # 不再是上千全亏


if __name__ == "__main__":
    test_heuristic_stop_uses_trough()
    test_heuristic_tp_uses_peak()
    test_recompute_long_pnl()
    test_repair_apply_heuristic()
    print("ok")
