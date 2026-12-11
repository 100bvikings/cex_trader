"""合约开仓信号：多空均启用；告警跟多 + 打分跟空（泵后衰竭）+ 技术共振。"""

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
    details: dict[str, Any] | None = None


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


def _short_modes(config: dict[str, Any]) -> set[str] | None:
    trig = short_triggers(config)
    modes = trig.get("modes")
    if modes is not None:
        return set(modes)
    # 兼容旧字段 mode
    return {str(trig.get("mode", "technical"))}


def short_pump_track_enabled(config: dict[str, Any]) -> bool:
    """是否跟踪泵峰以便后续打分/衰竭开空。"""
    trig = short_triggers(config)
    if not trig.get("enabled", True):
        return False
    modes = _short_modes(config)
    if modes is None:
        return False
    return bool(modes & {"exhaustion", "alert_follow"})


def short_exhaustion_enabled(config: dict[str, Any]) -> bool:
    """兼容旧名：泵峰跟踪 / 打分跟空是否启用。"""
    return short_pump_track_enabled(config)


def short_score_follow_enabled(config: dict[str, Any]) -> bool:
    """打分跟空（对称于做多 alert_follow）。"""
    trig = short_triggers(config)
    if not trig.get("enabled", True):
        return False
    modes = _short_modes(config) or set()
    return "alert_follow" in modes


def technical_opens_enabled(config: dict[str, Any]) -> bool:
    tech = technical_triggers(config)
    if not tech.get("enabled", True):
        return False
    long_ok = long_triggers(config).get("enabled", True)
    short_ok = short_triggers(config).get("enabled", True)
    return bool(long_ok or short_ok)


def compute_short_follow_score(
    *,
    pump_score: float,
    pullback_pct: float,
    pullback_need: float,
    rsi: float | None = None,
    bear_pattern: bool = False,
) -> tuple[float, dict[str, Any]]:
    """泵后开空打分（0–100），对称于做多的买入分。

    - 继承泵分作为「标的质量」
    - 回撤达标后，超额回撤加分
    - RSI 仍偏热 / 出现看跌形态再加确认分
    """
    notes: list[str] = []
    need = max(0.1, float(pullback_need))
    pb = float(pullback_pct)
    if pb < need:
        return 0.0, {
            "pump_score": float(pump_score),
            "pullback_pct": round(pb, 2),
            "pullback_need": need,
            "notes": ["回撤未达标"],
        }

    base = float(pump_score)
    # 极端高分泵略降：更容易假摔反抽
    if base >= 90:
        base -= 4
        notes.append("极端泵分微调-4")
    excess = pb - need
    depth_bonus = min(12.0, excess * 1.2)
    if depth_bonus > 0:
        notes.append(f"超额回撤+{depth_bonus:.1f}")
    rsi_adj = 0.0
    if rsi is not None:
        if rsi >= 75:
            rsi_adj = 6.0
            notes.append(f"RSI{rsi:.0f}过热+6")
        elif rsi >= 65:
            rsi_adj = 3.0
            notes.append(f"RSI{rsi:.0f}+3")
        elif rsi <= 40:
            rsi_adj = -8.0
            notes.append(f"RSI{rsi:.0f}已冷-8")
    pat_adj = 0.0
    if bear_pattern:
        pat_adj = 6.0
        notes.append("看跌形态+6")
    total = max(0.0, min(100.0, base + depth_bonus + rsi_adj + pat_adj))
    return round(total, 1), {
        "pump_score": float(pump_score),
        "pullback_pct": round(pb, 2),
        "pullback_need": need,
        "depth_bonus": round(depth_bonus, 2),
        "rsi": rsi,
        "rsi_adj": rsi_adj,
        "bear_pattern": bear_pattern,
        "pat_adj": pat_adj,
        "notes": notes,
    }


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
    """记录可用于打分跟空 / 衰竭开空的泵告警峰值。"""
    if not short_pump_track_enabled(config):
        return
    trig = short_triggers(config)
    types = set(trig.get("pump_alert_types") or ["PUMP_USDT_M", "RESONANCE"])
    if alert_type not in types:
        return
    if float(score) < float(trig.get("min_pump_score", 55)):
        return
    prev = store.get(symbol)
    if prev and float(price) <= float(prev.get("peak_price", 0)):
        # 仅抬升峰值时间与分数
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
    rsi: float | None = None,
    bear_pattern: bool = False,
) -> FuturesOpenIntent | None:
    """泵后回撤开空：打分门槛对称做多（min_score），或纯 exhaustion 幅度触发。

    pump_lookback_hours<=0 表示不限时窗。
    """
    if not short_pump_track_enabled(config):
        return None
    trig = short_triggers(config)
    modes = _short_modes(config) or set()
    use_score = "alert_follow" in modes
    use_exhaustion = "exhaustion" in modes or str(trig.get("mode", "")) == "exhaustion"
    if not use_score and not use_exhaustion:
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

    pump_score = float(prev.get("score") or trig.get("min_pump_score") or 55)
    short_score, detail = compute_short_follow_score(
        pump_score=pump_score,
        pullback_pct=pullback,
        pullback_need=need,
        rsi=rsi,
        bear_pattern=bear_pattern,
    )

    min_score = float(trig.get("min_score", 70))
    # 打分跟空：必须过 min_score；纯 exhaustion 模式仍可用幅度触发但建议也过门
    if use_score:
        if short_score < min_score:
            update_pump_peak(store, symbol, price)
            return None
        alert_type = "SHORT_SCORE_FOLLOW"
        reason = (
            f"打分跟空{short_score:.0f}≥{min_score:g} "
            f"回撤{pullback:.1f}%≥{need:g}% (peak={peak:.6g} pump={pump_score:.0f})"
        )
    else:
        # 仅 exhaustion：幅度达标即开，分数写入便于复盘
        alert_type = "SHORT_EXHAUSTION"
        reason = f"泵后回撤{pullback:.1f}%≥{need:g}% (peak={peak:.6g})"
        if short_score < min_score and trig.get("exhaustion_require_min_score", False):
            update_pump_peak(store, symbol, price)
            return None

    store.pop(symbol, None)
    return FuturesOpenIntent(
        symbol=symbol,
        side="SHORT",
        reason=reason,
        alert_type=alert_type,
        price=price,
        score=short_score if use_score else pump_score,
        style="scalp",
        details={
            **detail,
            "peak_price": peak,
            "price": float(price),
            "pump_alert_type": prev.get("alert_type"),
            "mode": "alert_follow" if use_score else "exhaustion",
        },
    )
