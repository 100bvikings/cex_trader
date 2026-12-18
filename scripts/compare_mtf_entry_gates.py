#!/usr/bin/env python3
"""对照旧口径（4h 上伪 1h）与新口径（真实 15m RSI / 1h 涨幅 + 回撤）的开仓门。

用法：
  python scripts/compare_mtf_entry_gates.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.alert_entry_context import check_long_pullback, note_long_pullback  # noqa: E402
from core.profit_management import chase_entry_adjustment  # noqa: E402


CFG_NEW = {
    "trading": {
        "profit_management": {
            "futures": {
                "chase_entry": {
                    "enabled": True,
                    "rsi_reduce": 68,
                    "size_mult_hot": 0.3,
                    "rsi_skip": 72,
                    "change_1h_reduce": 5,
                    "change_1h_skip": 10,
                }
            }
        },
        "futures_paper": {
            "open_triggers": {
                "long": {
                    "min_score": 80,
                    "entry": {
                        "pullback": {
                            "enabled": True,
                            "min_pullback_pct": 3.0,
                            "max_wait_minutes": 90,
                            "cool_rsi_below": 68,
                        }
                    },
                }
            }
        },
    }
}


def gate(label: str, *, score: float, rsi: float, chg1h: float) -> dict:
    open_score_ok = score >= 80
    size_mult, note = chase_entry_adjustment(
        side="LONG", rsi=rsi, change_1h_pct=chg1h, config=CFG_NEW
    )
    return {
        "label": label,
        "score_ok": open_score_ok,
        "chase_mult": size_mult,
        "chase_note": note,
        "immediate_open": open_score_ok and size_mult > 0,
    }


def main() -> None:
    # BOT 上海 2026-12-17 03:57 A 94.6：真实明细 rsi≈71.5, 1h≈+11.6
    bot = gate("BOT A94.6 true-1h", score=94.6, rsi=71.5, chg1h=11.6)
    # 旧 4h 误口径：若把 12*4h 当 1h，常得到「看起来没那么热」的假 1h，或完全错位
    bot_wrong = gate("BOT A94.6 fake-48h-as-1h", score=94.6, rsi=71.5, chg1h=4.0)

    print("=== immediate open gate ===")
    for row in (bot, bot_wrong):
        print(row)

    store: dict = {}
    t0 = datetime(2026, 12, 17, 3, 57, tzinfo=timezone.utc)
    note_long_pullback(
        store,
        symbol="BOTUSDT",
        price=19.59,
        score=94.6,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        alert_level="A",
        reason=str(bot["chase_note"] or "chase"),
        config=CFG_NEW,
        rsi=71.5,
        change_1h_pct=11.6,
    )
    intent = check_long_pullback(
        store,
        symbol="BOTUSDT",
        price=18.90,
        now=t0 + timedelta(minutes=30),
        config=CFG_NEW,
        rsi=65.0,
        change_1h_pct=4.0,
    )
    print("=== pullback after chase skip ===")
    print(
        {
            "queued": True,
            "pullback_open": intent is not None,
            "pullback_pct": None if intent is None else round(intent["pullback_pct"], 2),
            "reason": None if intent is None else intent["reason"],
        }
    )


if __name__ == "__main__":
    main()
