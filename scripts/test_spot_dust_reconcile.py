"""现货关闭后，对账不能把账户里的尘仓重新写成持仓。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
import trading.exchange_balances as bal
import trading.mode_util as mode_util
from trading.reconcile_positions import (
    reconcile_local_positions_from_exchange,
    spot_trading_enabled,
)


def test_disabled_spot_does_not_recreate_dust() -> None:
    assert spot_trading_enabled({"trading": {"live": {"spot_enabled": False}}}) is False
    assert spot_trading_enabled({"trading": {"mode": "binance_demo"}}) is False
    assert spot_trading_enabled({"trading": {"live": {"spot_enabled": True}}}) is True

    orig_mode = mode_util.is_exchange_execution
    orig_risk = bal.fetch_futures_position_risk
    orig_spot = bal.fetch_spot_asset_balances
    mode_util.is_exchange_execution = lambda cfg: True
    bal.fetch_futures_position_risk = lambda cfg: []
    bal.fetch_spot_asset_balances = lambda cfg, include_usdt=False: [
        {"asset": "CYPHB", "free": 0.0787, "locked": 0.0, "total": 0.0787}
    ]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            with db.session() as conn:
                db.insert_position(
                    conn,
                    {
                        "symbol": "CYPHBUSDT",
                        "market": "spot",
                        "entry_price": 21.35,
                        "entry_cost_usdt": 1.68,
                        "quantity": 0.0787,
                        "peak_price": 21.35,
                        "status": "open",
                        "entry_time": "2026-12-31T05:50:01+00:00",
                        "run_id": "live",
                        "exchange": "binance",
                    },
                )
            out = reconcile_local_positions_from_exchange(
                db,
                {
                    "trading": {
                        "mode": "binance_demo",
                        "live": {"spot_enabled": False},
                    }
                },
                rest=SimpleNamespace(),
            )
            assert out.get("ok") is True
            with db.session() as conn:
                opens = db.get_open_positions(conn, "live", market="spot")
            assert opens == []
    finally:
        mode_util.is_exchange_execution = orig_mode
        bal.fetch_futures_position_risk = orig_risk
        bal.fetch_spot_asset_balances = orig_spot


if __name__ == "__main__":
    test_disabled_spot_does_not_recreate_dust()
    print("ok")
