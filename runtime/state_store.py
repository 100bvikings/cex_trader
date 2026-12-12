"""运行时状态持久化（共振、模拟盘锁、监控统计）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from core.resonance import PendingPump, ResonanceTracker

# 资金/wipe 等按所隔离的 key；策略级（resonance/locks/stats）仍共享
_VENUE_SCOPED_KEYS = frozenset(
    {
        "exchange_baseline_equity",
        "trading_data_wiped_for_exchange",
        "futures_funding",
        "futures_pump_store",
    }
)


def venue_runtime_key(key: str, exchange: str = "binance") -> str:
    """币安保持原 key（兼容旧库）；其它所用 `{exchange}:{key}`。"""
    ex = (exchange or "binance").strip().lower() or "binance"
    if ex == "binance" or key not in _VENUE_SCOPED_KEYS:
        return key
    return f"{ex}:{key}"


def get_venue_runtime_state(
    db: Any, conn: Any, key: str, *, exchange: str = "binance"
) -> Any | None:
    return db.get_runtime_state(conn, venue_runtime_key(key, exchange))


def set_venue_runtime_state(
    db: Any, conn: Any, key: str, value: Any, *, exchange: str = "binance"
) -> None:
    db.set_runtime_state(conn, venue_runtime_key(key, exchange), value)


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


def save_signal_sources(db: Any, conn: Any, sources: list[dict[str, Any]]) -> None:
    """供只读 API 总览展示；monitor 定期写入。"""
    db.set_runtime_state(
        conn,
        "signal_sources",
        {"items": list(sources or []), "updated_at": datetime.now().isoformat()},
    )


def load_signal_sources(db: Any, conn: Any) -> list[dict[str, Any]] | None:
    data = db.get_runtime_state(conn, "signal_sources")
    if not isinstance(data, dict):
        return None
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return None
    return [x for x in items if isinstance(x, dict)]
