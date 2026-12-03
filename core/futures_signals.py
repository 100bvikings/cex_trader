"""合约开仓信号：多空均启用；泵后衰竭开空 + 告警跟多 + 技术共振。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

PositionSide = Literal["LONG", "SHORT"]


@dataclass
class FuturesOpenIntent:
    symbol: str
    side: PositionSide
    reason: str
    alert_type: str
    price: float | None = None
    score: float = 0.0
    max_hold_hours: float | None = None
    size_mult: float = 1.0
    style: str = "structure"  # structure | scalp


def _cfg(config: dict[str, Any]) -> dict[str, Any]:
    return config.get("trading", {}).get("futures_paper", {})


def long_triggers(config: dict[str, Any]) -> dict[str, Any]:
    return _cfg(config).get("open_triggers", {}).get("long", {}) or {}


def short_triggers(config: dict[str, Any]) -> dict[str, Any]:
    return _cfg(config).get("open_triggers", {}).get("short", {}) or {}


def technical_triggers(config: dict[str, Any]) -> dict[str, Any]:
    return _cfg(config).get("technical", {}) or {}


def should_open_long_on_alert(
    config: dict[str, Any],
    *,
    alert_type: str,
    alert_level: str,
    score: float,
) -> bool:
    trig = long_triggers(config)
    if not trig.get("enabled", True):
        return False
    modes = trig.get("modes")
    if modes is not None and "alert_follow" not in set(modes):
        return False
    types = set(trig.get("alert_types") or ["PUMP_USDT_M", "RESONANCE"])
    levels = set(trig.get("alert_levels") or ["A", "S"])
    if alert_type not in types or alert_level not in levels:
        return False
    return float(score) >= float(trig.get("min_score", 60))


def short_exhaustion_enabled(config: dict[str, Any]) -> bool:
    trig = short_triggers(config)
    if not trig.get("enabled", True):
        return False
    modes = trig.get("modes")
    if modes is not None:
        return "exhaustion" in set(modes)
    # 默认开空走 technical（4h+1h）；泵后回撤需显式 mode/modes=exhaustion
    return str(trig.get("mode", "technical")) == "exhaustion"


def technical_opens_enabled(config: dict[str, Any]) -> bool:
    tech = technical_triggers(config)
    if not tech.get("enabled", True):
        return False
    long_ok = long_triggers(config).get("enabled", True)
    short_ok = short_triggers(config).get("enabled", True)
    return bool(long_ok or short_ok)


def note_pump_for_short(
    store: dict[str, dict[str, Any]],
    *,
    symbol: str,
    price: float,
    score: float,
    signal_time: datetime,
    alert_type: str,
    config: dict[str, Any],
) -> None:
    """记录可用于衰竭开空的泵告警峰值。"""
    if not short_exhaustion_enabled(config):
        return
    trig = short_triggers(config)
    types = set(trig.get("pump_alert_types") or ["PUMP_USDT_M", "RESONANCE"])
    if alert_type not in types:
        return
    if float(score) < float(trig.get("min_pump_score", 55)):
        return
    prev = store.get(symbol)
    if prev and float(price) <= float(prev.get("peak_price", 0)):
        # 仅抬升峰值
        store[symbol] = {
            **prev,
            "time": signal_time,
            "score": max(float(prev.get("score", 0)), float(score)),
            "alert_type": alert_type,
        }
        return
    store[symbol] = {
        "time": signal_time,
        "peak_price": float(price),
        "score": float(score),
        "alert_type": alert_type,
    }


def update_pump_peak(store: dict[str, dict[str, Any]], symbol: str, price: float) -> None:
    prev = store.get(symbol)
    if not prev:
        return
    if float(price) > float(prev.get("peak_price", 0)):
        prev["peak_price"] = float(price)


def check_short_exhaustion(
    store: dict[str, dict[str, Any]],
    *,
    symbol: str,
    price: float,
    now: datetime,
    config: dict[str, Any],
) -> FuturesOpenIntent | None:
    """泵后回撤开空（可选）。pump_lookback_hours<=0 表示不限时窗。

    默认配置已改为只用技术开空（4h 趋势 + 1h 形态），本路径需 modes 含 exhaustion。
    """
    if not short_exhaustion_enabled(config):
        return None
    trig = short_triggers(config)
    mode = str(trig.get("mode", "exhaustion"))
    if mode != "exhaustion" and "exhaustion" not in set(trig.get("modes") or []):
        return None
    prev = store.get(symbol)
    if not prev:
        return None
    lookback = float(trig.get("pump_lookback_hours", 0) or 0)
    signal_time = prev.get("time")
    if isinstance(signal_time, str):
        try:
            signal_time = datetime.fromisoformat(signal_time.replace("Z", "+00:00"))
        except ValueError:
            return None
    if signal_time.tzinfo is None:
        signal_time = signal_time.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    # lookback<=0：取消「N 小时内」限制，只看回撤幅度
    if lookback > 0 and now - signal_time > timedelta(hours=lookback):
        store.pop(symbol, None)
        return None
    peak = float(prev.get("peak_price") or 0)
    if peak <= 0 or price <= 0:
        return None
    pullback = (peak - price) / peak * 100
    need = float(trig.get("pullback_pct", 8))
    if pullback < need:
        update_pump_peak(store, symbol, price)
        return None
    store.pop(symbol, None)
    return FuturesOpenIntent(
        symbol=symbol,
        side="SHORT",
        reason=f"泵后回撤{pullback:.1f}%≥{need:g}% (peak={peak:.6g})",
        alert_type="SHORT_EXHAUSTION",
        price=price,
        score=float(prev.get("score") or trig.get("min_pump_score") or 55),
    )
