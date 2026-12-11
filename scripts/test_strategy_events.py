#!/usr/bin/env python3
"""strategy_events 表写入 / 查询自测。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from core.strategy_log import log_strategy_event


def main() -> None:
    with tempfile.TemporaryDirectory() as td:
        db = Database(Path(td) / "t.db")
        with db.session() as conn:
            eid = log_strategy_event(
                db,
                conn,
                event_type="open_skip",
                symbol="TESTUSDT",
                side="LONG",
                score=82.0,
                price=1.23,
                reason="追高跳过 RSI88",
                details={"rsi": 88, "size_mult": 0.0},
            )
            assert eid and eid > 0
            rows = db.get_strategy_events(conn, symbol="TESTUSDT", limit=5)
            assert len(rows) == 1
            assert rows[0]["event_type"] == "open_skip"
            assert "RSI" in (rows[0]["reason"] or "")
            assert "rsi" in (rows[0]["details_json"] or "")
        print("test_strategy_events: OK")


if __name__ == "__main__":
    main()
