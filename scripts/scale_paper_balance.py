#!/usr/bin/env python3
"""按比率缩放模拟盘 DB 中的 USDT 金额与持仓数量（价格不变）。"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def scale_db(db_path: Path, ratio: float) -> None:
    if ratio <= 0:
        raise ValueError("ratio must be positive")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE account_snapshots SET balance_usdt = balance_usdt * ?", (ratio,))
        conn.execute(
            "UPDATE positions SET entry_cost_usdt = entry_cost_usdt * ?, quantity = quantity * ?",
            (ratio, ratio),
        )
        conn.execute(
            """UPDATE trade_records SET
                 cost_usdt = cost_usdt * ?,
                 quantity = quantity * ?,
                 pnl_usdt = CASE WHEN pnl_usdt IS NOT NULL THEN pnl_usdt * ? ELSE NULL END,
                 fee_usdt = COALESCE(fee_usdt, 0) * ?""",
            (ratio, ratio, ratio, ratio),
        )
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='backtest_runs'"
            )
        }
        if tables:
            conn.execute(
                """UPDATE backtest_runs SET
                     initial_balance = initial_balance * ?,
                     final_balance = final_balance * ?""",
                (ratio, ratio),
            )
        conn.commit()
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Scale paper trading balances in trades.db")
    parser.add_argument("-d", "--db", default="data/trades.db", help="Path to trades.db")
    parser.add_argument("--from-balance", type=float, default=100_000.0)
    parser.add_argument("--to-balance", type=float, default=1_500.0)
    parser.add_argument("--ratio", type=float, help="Override ratio (to/from)")
    args = parser.parse_args()

    ratio = args.ratio if args.ratio is not None else args.to_balance / args.from_balance
    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"DB not found: {db_path}")

    scale_db(db_path, ratio)
    print(f"Scaled {db_path} by ratio {ratio:.6f} ({args.from_balance} -> {args.to_balance} USDT)")


if __name__ == "__main__":
    main()
