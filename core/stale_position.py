"""凌晨 stale 持仓清理 — 满员时释放低效槽位，不做全平。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
T = TypeVar("T")


@dataclass(frozen=True)
class StaleCleanupConfig:
    enabled: bool = True
    shanghai_hour: int = 0
    shanghai_minute: int = 5
    trigger_min_open: int = 8
    target_max_open: int = 7
    protect_min_profit_pct: float = 10.0
    deep_loss_pct: float = -8.0
    zombie_hours: float = 24.0
    zombie_max_profit_pct: float = 3.0
    momentum_hours: float = 12.0
    momentum_max_change_4h_pct: float = 0.0


def load_stale_cleanup_config(config: dict[str, Any]) -> StaleCleanupConfig:
    raw = config.get("runtime", {}).get("stale_position_cleanup", {})
    return StaleCleanupConfig(
        enabled=bool(raw.get("enabled", True)),
        shanghai_hour=int(raw.get("shanghai_hour", 0)),
        shanghai_minute=int(raw.get("shanghai_minute", 5)),
        trigger_min_open=int(raw.get("trigger_min_open", 8)),
        target_max_open=int(raw.get("target_max_open", 7)),
        protect_min_profit_pct=float(raw.get("protect_min_profit_pct", 10.0)),
        deep_loss_pct=float(raw.get("deep_loss_pct", -8.0)),
        zombie_hours=float(raw.get("zombie_hours", 24.0)),
        zombie_max_profit_pct=float(raw.get("zombie_max_profit_pct", 3.0)),
        momentum_hours=float(raw.get("momentum_hours", 12.0)),
        momentum_max_change_4h_pct=float(raw.get("momentum_max_change_4h_pct", 0.0)),
    )


def position_hold_hours(entry_time: Any, now: datetime) -> float:
    if isinstance(entry_time, str):
        et = datetime.fromisoformat(entry_time.replace("Z", "+00:00"))
    else:
        et = entry_time
    if et.tzinfo is None:
        et = et.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return max((now - et).total_seconds() / 3600.0, 0.0)


def stale_reason(
    *,
    pnl_pct: float,
    hold_hours: float,
    change_4h_pct: float,
    cfg: StaleCleanupConfig,
) -> str | None:
    if pnl_pct >= cfg.protect_min_profit_pct:
        return None
    if pnl_pct <= cfg.deep_loss_pct:
        return f"deep loss {pnl_pct:+.1f}%"
    if hold_hours >= cfg.zombie_hours and pnl_pct < cfg.zombie_max_profit_pct:
        return f"zombie {hold_hours:.0f}h pnl {pnl_pct:+.1f}%"
    if hold_hours >= cfg.momentum_hours and change_4h_pct < cfg.momentum_max_change_4h_pct:
        return f"momentum fade 4h {change_4h_pct:+.1f}%"
    return None


def select_stale_closures(
    items: list[tuple[T, float, float, float]],
    cfg: StaleCleanupConfig,
) -> list[tuple[T, str]]:
    """items: (position, pnl_pct, hold_hours, change_4h_pct)."""
    if len(items) < cfg.trigger_min_open:
        return []
    eligible: list[tuple[T, str, float]] = []
    for pos, pnl, hold_h, chg_4h in items:
        reason = stale_reason(
            pnl_pct=pnl,
            hold_hours=hold_h,
            change_4h_pct=chg_4h,
            cfg=cfg,
        )
        if reason:
            eligible.append((pos, reason, pnl))
    eligible.sort(key=lambda x: x[2])
    need = len(items) - cfg.target_max_open
    if need <= 0:
        return []
    return [(pos, reason) for pos, reason, _ in eligible[:need]]


def shanghai_cleanup_moments(
    start: datetime,
    end: datetime,
    cfg: StaleCleanupConfig,
) -> list[datetime]:
    """Return UTC timestamps for each configured Shanghai cleanup slot in [start, end]."""
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    local = start.astimezone(SHANGHAI).replace(
        hour=cfg.shanghai_hour,
        minute=cfg.shanghai_minute,
        second=0,
        microsecond=0,
    )
    if local.astimezone(timezone.utc) < start:
        local += timedelta(days=1)
    out: list[datetime] = []
    while True:
        utc = local.astimezone(timezone.utc)
        if utc > end:
            break
        if utc >= start:
            out.append(utc)
        local += timedelta(days=1)
    return out
