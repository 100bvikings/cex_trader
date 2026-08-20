"""运行时状态持久化（共振、模拟盘锁、监控统计）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from core.resonance import PendingPump, ResonanceTracker


def resonance_to_json(tracker: ResonanceTracker) -> dict[str, Any]:
    pending: dict[str, dict[str, Any]] = {}
    for base, sides in tracker._pending.items():
        pending[base] = {}
        for market, pump in sides.items():
            pending[base][market] = {
                "symbol": pump.symbol,
                "market": pump.market,
                "score": pump.score,
                "price": pump.price,
                "signal_time": pump.signal_time.isoformat(),
                "alert_type": pump.alert_type,
            }
    return {"pending": pending}


def resonance_from_json(data: dict[str, Any], tracker: ResonanceTracker) -> None:
    pending = data.get("pending", {})
    tracker._pending = {}
    for base, sides in pending.items():
        tracker._pending[base] = {}
        for market, p in sides.items():
            tracker._pending[base][market] = PendingPump(
                symbol=p["symbol"],
                market=p["market"],
                score=float(p["score"]),
                price=float(p["price"]),
                signal_time=datetime.fromisoformat(p["signal_time"]),
                alert_type=p["alert_type"],
            )


def save_resonance(db: Any, conn: Any, tracker: ResonanceTracker) -> None:
    db.set_runtime_state(conn, "resonance_pending", resonance_to_json(tracker))


def load_resonance(db: Any, conn: Any, tracker: ResonanceTracker) -> None:
    data = db.get_runtime_state(conn, "resonance_pending")
    if data:
        resonance_from_json(data, tracker)


def save_paper_locks(
    db: Any,
    conn: Any,
    *,
    session_locked: bool,
    symbol_locked: list[str],
    buy_cooldown_until: str | None = None,
    symbol_cooldowns: dict[str, str] | None = None,
) -> None:
    db.set_runtime_state(
        conn,
        "paper_buy_locks",
        {
            "session_locked": session_locked,
            "symbol_locked": symbol_locked,
            "buy_cooldown_until": buy_cooldown_until,
            "symbol_cooldowns": symbol_cooldowns or {},
        },
    )


def load_paper_locks(db: Any, conn: Any) -> dict[str, Any]:
    data = db.get_runtime_state(conn, "paper_buy_locks")
    if not data:
        return {
            "session_locked": False,
            "symbol_locked": [],
            "buy_cooldown_until": None,
            "symbol_cooldowns": {},
        }
    data.setdefault("symbol_cooldowns", {})
    return data


def save_monitor_stats(db: Any, conn: Any, stats: dict[str, Any]) -> None:
    db.set_runtime_state(conn, "monitor_stats", stats)


def load_monitor_stats(db: Any, conn: Any) -> dict[str, Any] | None:
    return db.get_runtime_state(conn, "monitor_stats")
