"""账户级熔断：当日已实现亏损超限、或连续亏损 N 仓后，暂停自动开仓。

只拦自动开仓，不平仓、不拦 Dashboard 手动开仓。状态完全由成交流水推导，
monitor / api / 回测各自计算都能得到同一结论，无需额外持久化。
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from trading.mode_util import is_exchange_execution

SHANGHAI = timezone(timedelta(hours=8))
CLOSE_SIDES = ("sell", "close_long", "close_short")
EXCHANGE_MODES = ("binance_demo", "live", "live_futures", "venue")
LOOKBACK_DAYS = 7


@dataclass
class BreakerStatus:
    enabled: bool
    tripped: bool = False
    kind: str | None = None
    reason: str = ""
    until: str | None = None
    daily_pnl_usdt: float = 0.0
    loss_streak: int = 0
    limits: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def breaker_cfg(config: dict[str, Any]) -> dict[str, Any]:
    return ((config.get("trading") or {}).get("circuit_breaker") or {})


def _parse_ts(raw: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _closed_positions(
    conn: sqlite3.Connection,
    *,
    config: dict[str, Any],
    run_id: str,
    since: datetime,
) -> list[tuple[datetime, float]]:
    """已全部平掉的仓位：(最后一次平仓时间, 净盈亏)，按时间升序。"""
    modes = EXCHANGE_MODES if is_exchange_execution(config) else ("paper",)
    mode_ph = ", ".join("?" for _ in modes)
    side_ph = ", ".join("?" for _ in CLOSE_SIDES)
    rows = conn.execute(
        f"""
        SELECT t.id, t.position_id, t.signal_time, t.pnl_usdt
        FROM trade_records t
        LEFT JOIN positions p ON p.id = t.position_id
        WHERE t.run_id = ?
          AND t.side IN ({side_ph})
          AND t.mode IN ({mode_ph})
          AND t.pnl_usdt IS NOT NULL
          AND COALESCE(p.status, 'closed') != 'open'
        ORDER BY t.id DESC
        LIMIT 2000
        """,
        (run_id, *CLOSE_SIDES, *modes),
    ).fetchall()
    by_pos: dict[Any, list[Any]] = {}
    for r in rows:
        ts = _parse_ts(r["signal_time"])
        if ts is None or ts < since:
            continue
        key = r["position_id"] if r["position_id"] is not None else f"t{r['id']}"
        slot = by_pos.setdefault(key, [ts, 0.0])
        slot[0] = max(slot[0], ts)
        slot[1] += float(r["pnl_usdt"] or 0)
    return sorted((ts, net) for ts, net in by_pos.values())


def evaluate_breaker(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    *,
    run_id: str = "live",
    now: datetime | None = None,
) -> BreakerStatus:
    cfg = breaker_cfg(config)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    daily_limit = float(cfg.get("daily_loss_limit_usdt") or 0)
    max_streak = int(cfg.get("max_consecutive_losses") or 0)
    pause_hours = float(cfg.get("pause_hours") or 0)
    status = BreakerStatus(
        enabled=bool(cfg.get("enabled", False)),
        limits={
            "daily_loss_limit_usdt": daily_limit,
            "max_consecutive_losses": max_streak,
            "pause_hours": pause_hours,
        },
    )
    if cfg.get("manual_pause", False):
        status.tripped = True
        status.kind = "manual"
        status.reason = "已在 Dashboard 手动暂停自动开仓，关闭「手动暂停开仓」后恢复"
        return status
    if not status.enabled:
        return status

    day_start = now.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    closes = [
        (ts, net)
        for ts, net in _closed_positions(
            conn, config=config, run_id=run_id, since=now - timedelta(days=LOOKBACK_DAYS)
        )
        if ts <= now
    ]

    daily = sum(net for ts, net in closes if ts >= day_start)
    status.daily_pnl_usdt = round(daily, 2)

    # 连亏计数：暂停期间平掉的仓不计；暂停结束后重新从 0 数
    streak = 0
    paused_until: datetime | None = None
    for ts, net in closes:
        if paused_until is not None and ts < paused_until:
            continue
        streak = streak + 1 if net < 0 else 0
        if max_streak > 0 and streak >= max_streak and pause_hours > 0:
            paused_until = ts + timedelta(hours=pause_hours)
            streak = 0
    status.loss_streak = streak

    if daily_limit > 0 and daily <= -daily_limit:
        status.tripped = True
        status.kind = "daily_loss"
        status.until = (day_start + timedelta(days=1)).isoformat()
        status.reason = (
            f"当日已实现亏损 {daily:.2f}U 达到上限 {daily_limit:.0f}U，暂停自动开仓至北京时间次日 0 点"
        )
    elif paused_until is not None and now < paused_until:
        status.tripped = True
        status.kind = "consecutive_losses"
        status.until = paused_until.isoformat()
        status.reason = (
            f"连续亏损 {max_streak} 仓，暂停自动开仓至 "
            f"{paused_until.astimezone(SHANGHAI):%m-%d %H:%M}（北京时间）"
        )
    return status
