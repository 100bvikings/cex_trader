"""仓位级胜率：分批平仓不应抬高 win_rate。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from analysis.db import Database
from api.trade_stats import position_close_stats


class PositionWinRateStatsTest(unittest.TestCase):
    def test_partials_count_as_one_position_win(self) -> None:
        path = tempfile.mktemp(suffix=".db")
        try:
            db = Database(path)
            with db.session() as conn:
                # 一仓：两笔分批盈利
                for i, pnl in enumerate((10.0, 20.0)):
                    conn.execute(
                        """INSERT INTO trade_records(
                             mode, symbol, market, side, price, quantity, cost_usdt,
                             alert_type, alert_level, score, signal_time, position_id,
                             pnl_usdt, pnl_pct, run_id, exchange_order_id, exchange, created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            "binance_demo",
                            "AAAUSDT",
                            "usdt_m",
                            "close_long",
                            1.0,
                            1.0,
                            50.0,
                            "FUT_PARTIAL_TAKE_PROFIT",
                            "A",
                            0,
                            "2026-12-01T00:00:00Z",
                            100,
                            pnl,
                            10.0,
                            "live",
                            f"oid-w-{i}",
                            "binance",
                            "2026-12-01T00:00:00",
                        ),
                    )
                # 一仓：整笔止损
                conn.execute(
                    """INSERT INTO trade_records(
                         mode, symbol, market, side, price, quantity, cost_usdt,
                         alert_type, alert_level, score, signal_time, position_id,
                         pnl_usdt, pnl_pct, run_id, exchange_order_id, exchange, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        "binance_demo",
                        "BBBUSDT",
                        "usdt_m",
                        "close_long",
                        1.0,
                        1.0,
                        200.0,
                        "FUT_STOP_LOSS",
                        "A",
                        0,
                        "2026-12-01T01:00:00Z",
                        101,
                        -40.0,
                        -20.0,
                        "live",
                        "oid-l-1",
                        "binance",
                        "2026-12-01T01:00:00",
                    ),
                )
                stats = position_close_stats(conn, exchange_only=True)
            self.assertEqual(stats["closed_fills"], 3)
            self.assertEqual(stats["closed_positions"], 2)
            self.assertEqual(stats["closed_wins"], 1)
            self.assertEqual(stats["win_rate"], 50.0)
            self.assertEqual(stats["avg_win_usdt"], 30.0)
            self.assertEqual(stats["avg_loss_usdt"], -40.0)
            self.assertEqual(stats["expectancy_usdt"], -5.0)
        finally:
            if os.path.exists(path):
                os.remove(path)


if __name__ == "__main__":
    unittest.main()
