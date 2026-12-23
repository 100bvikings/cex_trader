#!/usr/bin/env python3
"""Demo 开仓成交回报缺均价时必须记账；对账后内存仓要回到宿主。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from trading.live_futures import LiveFuturesExecutor
from trading.reconcile_positions import reconcile_local_positions_from_exchange


class _FillClient:
    def __init__(self) -> None:
        self.api_key = "k"
        self.api_secret = "s"
        self.base_url = "https://demo-fapi.binance.com"

    def request(self, method, path, params=None, *, signed=False):
        if path == "/fapi/v1/userTrades":
            return []
        if path == "/fapi/v1/ticker/price":
            return {"symbol": (params or {}).get("symbol"), "price": "0.20"}
        if path == "/fapi/v1/order":
            return {
                "orderId": (params or {}).get("orderId"),
                "status": "FILLED",
                "avgPrice": None,
                "executedQty": "744",
                "cumQuote": None,
            }
        raise AssertionError(f"unexpected {method} {path}")


def _executor() -> LiveFuturesExecutor:
    fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
    fut._client = _FillClient()
    fut.db = None
    return fut


def test_demo_filled_order_without_avg_price_uses_fallback() -> None:
    fut = _executor()
    order = {
        "orderId": 333321328,
        "status": "FILLED",
        "avgPrice": None,
        "executedQty": "744",
        "symbol": "MAGMAUSDT",
    }
    avg, filled, fee = fut._resolve_open_fill(
        order, symbol="MAGMAUSDT", fallback_price=0.20158
    )
    assert filled == 744.0
    assert abs(avg - 0.20158) < 1e-9
    assert fee == 0.0


def test_restore_sees_reconciled_db_position() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
        fut.db = db
        fut.run_id = "live"
        fut._positions = {}
        with db.session() as conn:
            db.insert_position(
                conn,
                {
                    "symbol": "ZECUSDT",
                    "market": "usdt_m",
                    "entry_price": 771.77,
                    "entry_cost_usdt": 30.0,
                    "quantity": 0.195,
                    "peak_price": 771.77,
                    "status": "open",
                    "entry_time": "2026-12-23T00:06:39+00:00",
                    "run_id": "live",
                    "position_side": "LONG",
                    "exchange": "binance",
                },
            )
            assert fut.get_open_positions() == []
            fut.restore_from_db(conn)
        opens = fut.get_open_positions()
        assert len(opens) == 1
        assert opens[0]["symbol"] == "ZECUSDT"


def test_reconcile_restores_host_behind_patrol_service() -> None:
    restored = {"n": 0}

    class _Fut:
        def restore_from_db(self, conn) -> None:
            restored["n"] += 1

    host = SimpleNamespace(paper=None, futures_paper=_Fut())
    patrol = SimpleNamespace(_h=host)

    import trading.reconcile_positions as rec

    orig_fut = rec.fetch_futures_position_risk if hasattr(rec, "fetch_futures_position_risk") else None
    # reconcile imports fetchers inside the function; patch the source modules
    import trading.exchange_balances as bal
    import trading.mode_util as mode_util

    orig_mode = mode_util.is_exchange_execution
    orig_risk = bal.fetch_futures_position_risk
    orig_spot = bal.fetch_spot_asset_balances
    mode_util.is_exchange_execution = lambda cfg: True
    bal.fetch_futures_position_risk = lambda cfg: []
    bal.fetch_spot_asset_balances = lambda cfg, include_usdt=False: []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            out = reconcile_local_positions_from_exchange(
                db,
                {"trading": {"mode": "binance_demo"}},
                monitor_ref=patrol,
            )
            assert out.get("ok") is True
            assert restored["n"] == 1
    finally:
        mode_util.is_exchange_execution = orig_mode
        bal.fetch_futures_position_risk = orig_risk
        bal.fetch_spot_asset_balances = orig_spot
        if orig_fut is not None:
            rec.fetch_futures_position_risk = orig_fut


if __name__ == "__main__":
    test_demo_filled_order_without_avg_price_uses_fallback()
    test_restore_sees_reconciled_db_position()
    test_reconcile_restores_host_behind_patrol_service()
    print("ok")
