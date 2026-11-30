#!/usr/bin/env python3
"""F1+F2 自测：双钱包划转 + 纸面合约开平仓/一键平仓。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from trading.futures_paper import PaperFuturesExecutor
from trading.paper import PaperTradingExecutor
from trading.wallets import DualWalletLedger


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "test.db")
        config = {
            "trading": {
                "paper": {"initial_balance_usdt": 1000, "fee_rate": 0.001, "fixed_usdt": 100},
                "futures_paper": {
                    "enabled": True,
                    "initial_balance_usdt": 0,
                    "default_leverage": 5,
                    "fixed_margin_usdt": 50,
                    "fee_rate": 0.0004,
                    "maintenance_margin_rate": 0.004,
                    "max_open_positions": 10,
                    "margin_type": "ISOLATED",
                },
            }
        }
        wallets = DualWalletLedger(db, run_id="live", spot_initial=1000, futures_initial=0)
        paper = PaperTradingExecutor(config, db, run_id="live", wallets=wallets)
        fut = PaperFuturesExecutor(config, db, wallets, run_id="live")

        with db.session() as conn:
            paper.init_run(conn)
            fut.restore_from_db(conn)
            assert abs(wallets.get("spot") - 1000) < 1e-6
            assert abs(wallets.get("usdt_m") - 0) < 1e-6

            # 划转 200 到合约
            tr = wallets.transfer(conn, from_wallet="spot", to_wallet="usdt_m", amount=200)
            paper.sync_spot_balance()
            assert tr["ok"]
            assert abs(wallets.get("spot") - 800) < 1e-6
            assert abs(wallets.get("usdt_m") - 200) < 1e-6
            assert abs(paper.get_balance() - 800) < 1e-6

            # 开多 BTCUSDT @ 100k，保证金 50，5x
            open_rec = fut.open_position(
                conn, symbol="BTCUSDT", side="LONG", price=100_000, margin_usdt=50, leverage=5
            )
            assert open_rec is not None
            assert open_rec.side == "open_long"
            # 扣保证金 50 + 手续费 0.0004 * 250 = 0.1
            assert abs(wallets.get("usdt_m") - (200 - 50 - 0.1)) < 1e-6

            # 同向不可重复开
            again = fut.open_position(
                conn, symbol="BTCUSDT", side="LONG", price=100_000, margin_usdt=50
            )
            assert again is None

            # Hedge：可开空
            short_rec = fut.open_position(
                conn, symbol="BTCUSDT", side="SHORT", price=100_000, margin_usdt=40, leverage=5
            )
            assert short_rec is not None
            assert short_rec.side == "open_short"

            pos_long = [p for p in fut.get_open_positions() if p["position_side"] == "LONG"][0]
            marked = fut.mark_unrealized(pos_long, 110_000)
            assert marked["pnl_usdt"] > 0

            # 平多盈利
            close_rec = fut.close_position(conn, int(pos_long["id"]), price=110_000, pct=100)
            assert close_rec is not None
            assert close_rec.pnl_usdt is not None and close_rec.pnl_usdt > 0

            # 一键平仓剩余空仓
            closed = fut.close_all(conn, {"BTCUSDT": 95_000})
            assert len(closed) == 1
            assert closed[0].side == "close_short"
            assert len(fut.get_open_positions()) == 0

            # 钱包仍为正
            assert wallets.get("usdt_m") > 0
            assert wallets.get("spot") == 800

            # 现货与合约持仓隔离
            spot_rows = db.get_open_positions(conn, "live", market="spot")
            fut_rows = db.get_open_positions(conn, "live", market="usdt_m")
            assert len(spot_rows) == 0
            assert len(fut_rows) == 0

            # 回划
            wallets.transfer(conn, from_wallet="usdt_m", to_wallet="spot", amount=50)
            paper.sync_spot_balance()
            assert paper.get_balance() == wallets.get("spot")

        print("OK: futures paper F1+F2 self-test passed")


if __name__ == "__main__":
    main()
