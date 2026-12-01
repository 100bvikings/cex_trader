#!/usr/bin/env python3
"""wipe_trading_data + exchange_order_id 列自测。"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        now = datetime.now(timezone.utc)
        with db.session() as conn:
            pid = db.insert_position(
                conn,
                {
                    "symbol": "BTCUSDT",
                    "market": "spot",
                    "entry_price": 100.0,
                    "entry_cost_usdt": 50.0,
                    "quantity": 0.5,
                    "peak_price": 100.0,
                    "entry_time": now.isoformat(),
                    "run_id": "live",
                    "exchange_order_id": "12345",
                },
            )
            db.insert_trade(
                conn,
                {
                    "mode": "paper",
                    "symbol": "BTCUSDT",
                    "market": "spot",
                    "side": "buy",
                    "price": 100.0,
                    "quantity": 0.5,
                    "cost_usdt": 50.0,
                    "signal_time": now.isoformat(),
                    "position_id": pid,
                    "run_id": "live",
                    "order_no": "buy-test",
                    "exchange_order_id": "12345",
                    "client_order_id": "abc",
                },
            )
            db.insert_account_snapshot(
                conn,
                timestamp=now,
                balance_usdt=1000,
                event="init",
                run_id="live",
                wallet="spot",
            )
            db.insert_alert(
                conn,
                {
                    "symbol": "BTCUSDT",
                    "market": "spot",
                    "alert_type": "PUMP_SPOT",
                    "alert_level": "A",
                    "score": 60,
                    "price": 100,
                    "signal_time": now.isoformat(),
                    "message": "x",
                    "score_breakdown": {},
                    "run_id": "live",
                    "trade_order_no": "buy-test",
                },
            )
            n_trades = conn.execute("SELECT COUNT(*) AS n FROM trade_records").fetchone()["n"]
            assert n_trades == 1
            counts = db.wipe_trading_data(conn)
            assert counts["trade_records"] == 1
            assert counts["positions"] == 1
            assert (
                conn.execute("SELECT COUNT(*) AS n FROM trade_records").fetchone()["n"] == 0
            )
            assert conn.execute("SELECT COUNT(*) AS n FROM positions").fetchone()["n"] == 0
            assert conn.execute("SELECT COUNT(*) AS n FROM alert_log").fetchone()["n"] == 1
            link = conn.execute(
                "SELECT trade_order_no FROM alert_log LIMIT 1"
            ).fetchone()["trade_order_no"]
            assert link is None
    print("OK: wipe_trading_data self-test passed")


if __name__ == "__main__":
    main()
