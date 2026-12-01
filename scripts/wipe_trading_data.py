#!/usr/bin/env python3
"""清空本地历史开单数据（持仓/成交/钱包快照）。

用法：
  python scripts/wipe_trading_data.py
  docker compose run --rm monitor wipe-trading
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from core.config import load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="Wipe local trading history")
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite path (default: config runtime.db_path)",
    )
    parser.add_argument(
        "--also-alerts",
        action="store_true",
        help="Also delete alert_log",
    )
    parser.add_argument(
        "--also-market",
        action="store_true",
        help="Also delete market_snapshots",
    )
    parser.add_argument("-y", "--yes", action="store_true", help="Skip confirm")
    args = parser.parse_args()

    cfg = load_config()
    db_path = Path(args.db or cfg.get("runtime", {}).get("db_path", "data/trades.db"))
    if not db_path.exists():
        print(f"DB not found: {db_path} (nothing to wipe)")
        return

    if not args.yes:
        print(f"About to wipe trading data in {db_path}")
        print("Tables: trade_records, positions, account_snapshots, wallet_transfers, daily_pnl_*")
        ans = input("Type YES to continue: ").strip()
        if ans != "YES":
            print("Aborted")
            return

    db = Database(db_path)
    with db.session() as conn:
        counts = db.wipe_trading_data(
            conn,
            keep_alerts=not args.also_alerts,
            keep_market_snapshots=not args.also_market,
        )
        # 标记已清理，monitor 启动时不再重复 wipe
        db.set_runtime_state(
            conn,
            "trading_data_wiped_for_exchange",
            {"wiped": True, "counts": counts},
        )
    print("Wiped:")
    for k, v in counts.items():
        print(f"  {k}: {v}")
    print("OK")


if __name__ == "__main__":
    main()
