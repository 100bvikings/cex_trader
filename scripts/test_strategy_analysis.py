#!/usr/bin/env python3
"""策略分析：平仓归因、跨日边界、模式隔离和门禁基线。"""

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from analysis.db import Database
from api.app import create_app
from api.strategy_analysis import build_strategy_analysis
from core.timezone_util import SHANGHAI

NOW = datetime(2026, 12, 14, 12, tzinfo=SHANGHAI)


class StrategyAnalysisTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "test.db")

    def position(self, *, mode="live_futures", side="open_long", signal="FUT_TECH_LONG",
                 end="2026-12-08T00:00:00+08:00", status="closed", exchange="binance",
                 run="live", pnl=6, partial=False, funding=0, order=None):
        entry = "2026-12-07T12:00:00Z"
        base = dict(symbol="XUSDT", market="spot" if side == "buy" else "usdt_m",
                    quantity=1, exchange=exchange, run_id=run)
        with self.db.session() as conn:
            pid = self.db.insert_position(conn, dict(
                base, entry_time=entry, status=status, entry_price=100, peak_price=110,
                entry_cost_usdt=100, funding_paid_usdt=funding,
            ))
            trade = dict(base, position_id=pid, mode=mode, price=100, cost_usdt=100, fee_usdt=1)
            self.db.insert_trade(conn, dict(trade, side=side, signal_time=entry,
                                            alert_type=signal, order_no=order))
            close = {"buy": "sell", "open_long": "close_long", "open_short": "close_short"}[side]
            if partial:
                self.db.insert_trade(conn, dict(trade, side=close, signal_time="2026-12-07T15:00:00Z",
                                                alert_type="FUT_PARTIAL_TAKE_PROFIT", pnl_usdt=3))
            self.db.insert_trade(conn, dict(trade, side=close, signal_time=end, pnl_usdt=pnl,
                                            alert_type="FUT_STOP_LOSS"))

    def test_final_close_includes_earlier_partials(self):
        self.position(partial=True, pnl=-4, funding=0.5)
        self.position(end="2026-12-07T15:59:59Z", pnl=40)
        self.position(end="2026-12-15T00:00:00Z")
        self.position(status="open", partial=True)
        self.position(pnl=None, partial=True)
        self.position(exchange="okx")
        self.position(run="backtest")
        data = build_strategy_analysis(self.db, 7, now=NOW)
        self.assertEqual(data["start"], "2026-12-08")
        book = data["books"]["live"]
        stats = book["metrics"]
        self.assertEqual(stats["trades"], 1)
        self.assertEqual(stats["net_pnl_usdt"], -1.5)
        self.assertEqual(stats["avg_hold_hours"], 4)
        self.assertEqual(book["by_exit_type"], {"FUT_STOP_LOSS": stats})
        self.assertEqual(book["by_side"], {"LONG": stats})
        self.assertEqual(book["by_entry_type"], {"FUT_TECH_LONG": stats})
        for days in (0, 30, 90):
            self.assertEqual(build_strategy_analysis(self.db, days, now=NOW)["books"]["live"]["metrics"]["trades"], 2)

    def test_sources_modes_and_directions(self):
        self.position(mode="live", side="buy", signal="MANUAL_OPEN")
        self.position(side="open_short", signal="FUT_TECH_SHORT", pnl=-3, order="open-1")
        self.position(mode="binance_demo", signal="UPBIT_LISTING", pnl=9)
        self.position(mode="paper", pnl=-2)
        with self.db.session() as conn:
            for n in range(2):
                self.db.insert_alert(conn, dict(symbol="XUSDT", market="usdt_m", alert_type="CUSTOM",
                                                alert_level="A", signal_time=NOW, trade_order_no="open-1",
                                                alert_no=f"example-{n}", signal_source="test_feed"))
        books = build_strategy_analysis(self.db, 7, now=NOW)["books"]
        live = books["live"]
        self.assertEqual(live["metrics"]["win_rate"], 50)
        self.assertEqual(live["metrics"]["profit_factor"], 2)
        self.assertEqual(live["metrics"]["net_pnl_usdt"], 3)
        self.assertEqual(set(live["by_source"]), {"manual", "test_feed"})
        self.assertEqual(set(live["by_side"]), {"SHORT", "SPOT"})
        self.assertEqual(books["demo"]["by_source"]["upbit_listing"]["net_pnl_usdt"], 9)
        self.assertIsNone(books["demo"]["metrics"]["profit_factor"])
        self.assertEqual(books["paper"]["metrics"]["net_pnl_usdt"], -2)

    def test_api_and_fixed_baseline(self):
        cfg = {
            "runtime": {"db_path": str(self.db.db_path)},
            "dashboard": {"auth": {"enabled": True, "username": "test", "password": "test"}},
            "binance": {"spot_base_url": "http://localhost", "futures_base_url": "http://localhost"},
        }
        path = "/api/strategy/analysis"
        with TestClient(create_app(cfg, read_only=True)) as client:
            self.assertEqual(client.get(path).status_code, 401)
            client.headers["Authorization"] = "Basic dGVzdDp0ZXN0"
            self.assertEqual(client.get(path + "?days=-1").status_code, 400)
            data = client.get(path + "?days=7").json()
            self.assertEqual(data["books"]["demo"]["metrics"]["trades"], 0)
            self.assertEqual(data["books"]["backtest"], client.get(path + "?days=0").json()["books"]["backtest"])
            with patch("api.strategy_analysis.current_backtest", return_value=None):
                self.assertIsNone(client.get(path).json()["baseline"])


if __name__ == "__main__":
    unittest.main()
