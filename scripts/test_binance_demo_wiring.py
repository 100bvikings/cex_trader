#!/usr/bin/env python3
"""币安 Demo 接线自测（不打真实 API）。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from trading.live_futures import LiveFuturesExecutor
from trading.live_spot import LiveSpotExecutor
from trading.mode_util import is_binance_demo, trading_mode


def main() -> None:
    assert trading_mode({"trading": {"mode": "binance_demo"}}) == "binance_demo"
    assert trading_mode({"trading": {"mode": "demo"}}) == "binance_demo"
    assert is_binance_demo({"trading": {"mode": "binance_demo"}})
    assert not is_binance_demo({"trading": {"mode": "paper"}})

    config = {
        "trading": {
            "enabled": True,
            "mode": "binance_demo",
            "paper": {"fixed_usdt": 10, "max_open_positions": 5, "fee_rate": 0.001},
            "futures_paper": {
                "enabled": True,
                "default_leverage": 5,
                "fixed_margin_usdt": 50,
                "max_open_positions": 10,
            },
            "live": {"spot_enabled": True, "usdt_m_enabled": True},
            "buy_triggers": {
                "alert_levels": ["A", "S"],
                "alert_types": ["PUMP_SPOT"],
                "min_score": 50,
            },
        },
        "binance": {"request_delay": 0.01},
    }

    # 无密钥时构造成功，但下单应失败
    os.environ.pop("BINANCE_DEMO_API_KEY", None)
    os.environ.pop("BINANCE_DEMO_API_SECRET", None)
    os.environ.pop("BINANCE_API_KEY", None)
    os.environ.pop("BINANCE_API_SECRET", None)

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        spot = LiveSpotExecutor(config, db, run_id="live")
        fut = LiveFuturesExecutor(config, db, run_id="live")
        assert spot.enabled is True
        assert fut.enabled is True
        assert fut.funding_enabled is False
        assert spot.get_balance() == 0.0  # 无密钥请求失败 → 0
        assert fut.get_wallet_balance() == 0.0

        try:
            fut.open_long("BTCUSDT", 0.001)
            raise AssertionError("should refuse without credentials when placing")
        except RuntimeError as exc:
            assert "credential" in str(exc).lower() or "disabled" in str(exc).lower() or "Missing" in str(exc)

    # paper 模式下 live futures 关闭
    paper_cfg = {
        "trading": {
            "mode": "paper",
            "futures_paper": {"enabled": True},
            "live": {"enabled": False, "usdt_m_enabled": False},
        },
        "binance": {},
    }
    fut2 = LiveFuturesExecutor(paper_cfg)
    assert fut2.enabled is False

    print("OK: binance demo wiring self-test passed")


if __name__ == "__main__":
    main()
