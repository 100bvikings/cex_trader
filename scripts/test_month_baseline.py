#!/usr/bin/env python3
"""月初基准：交易所模式优先读模拟盘资金。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from api.portfolio import month_start_equity, resolve_equity_baseline


def main() -> None:
    # 无上月点、有交易所基准 → 用交易所
    eq = month_start_equity(
        [{"timestamp": "2026-12-01T01:00:00+00:00", "balance": 0}],
        "2026-11-30T16:00:00+00:00",
        1500,
        exchange_baseline=10000,
    )
    assert abs(eq - 10000) < 1e-6, eq

    # 有上月末 → 仍用上月末
    eq2 = month_start_equity(
        [
            {"timestamp": "2026-11-30T15:00:00+00:00", "balance": 9800},
            {"timestamp": "2026-12-01T01:00:00+00:00", "balance": 9900},
        ],
        "2026-11-30T16:00:00+00:00",
        1500,
        exchange_baseline=10000,
    )
    assert abs(eq2 - 9800) < 1e-6, eq2

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        cfg = {"trading": {"mode": "binance_demo", "paper": {"initial_balance_usdt": 1500}}}
        with db.session() as conn:
            # 无状态时回退 paper（无 monitor）
            assert resolve_equity_baseline(conn, config=cfg) == 1500
            conn.execute(
                """INSERT INTO runtime_state (key, value_json, updated_at)
                   VALUES ('exchange_baseline_equity', ?, '2026-12-01T00:00:00')""",
                (json.dumps({"equity": 10000.0}),),
            )
            assert resolve_equity_baseline(conn, config=cfg) == 10000.0

            paper_cfg = {"trading": {"mode": "paper", "paper": {"initial_balance_usdt": 1500}}}
            assert resolve_equity_baseline(conn, config=paper_cfg) == 1500

    print("OK: month baseline self-test passed")


if __name__ == "__main__":
    main()
