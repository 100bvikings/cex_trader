"""急跌锤子快反弹 / 急拉见顶快回撤 — 短线快进快出。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from core.indicators import ma_invalidated
from core.models import Candle
from core.patterns.builtin import detect_patterns
from core.trend_context import allow_long, allow_short


def _scalp_blocked_by_ma(candles: list[Candle], *, side: str, config: dict) -> bool:
    risk = (
        (config.get("trading") or {})
        .get("futures_paper", {})
        .get("risk", {})
        or {}
    )
    ma_inv = risk.get("ma_invalidation") or {}
    if not bool(ma_inv.get("enabled", True)):
        return False
    if not bool(ma_inv.get("reject_entry_if_invalid", True)):
        return False
    return ma_invalidated(
        candles,
        side=side,
        period=int(ma_inv.get("period", 25)),
        kind=str(ma_inv.get("kind", "sma")),
        break_tol_pct=float(ma_inv.get("break_tol_pct", 0.3)),
    )

Side = Literal["LONG", "SHORT"]


@dataclass
class ScalpIntent:
    side: Side
    reason: str
    alert_type: str
    score: float
    max_hold_hours: float
    size_mult: float
    pattern_id: str


def _scalp_cfg(config: dict[str, Any]) -> dict[str, Any]:
    return (config.get("trading") or {}).get("scalp_reversal") or {}


def _move_pct(candles: list[Candle], lookback: int) -> float:
    if len(candles) < lookback + 1:
        return 0.0
    start = float(candles[-(lookback + 1)].close)
    end = float(candles[-1].close)
    if start <= 0:
        return 0.0
    return (end - start) / start * 100


def _pattern_scores(config: dict[str, Any]) -> tuple[dict, dict]:
    pat = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
    )
    return pat.get("scores") or {}, pat.get("params") or {}


def detect_rebound_long(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    trend_candles: list[Candle] | None = None,
) -> ScalpIntent | None:
    """快速下跌后出现长下影/锤子 → 抓短线反弹。"""
    root = _scalp_cfg(config)
    if not root.get("enabled", True):
        return None
    cfg = root.get("rebound_long") or {}
    if not cfg.get("enabled", True):
        return None
    lookback = int(cfg.get("lookback_bars", 6))
    min_drop = float(cfg.get("min_drop_pct", 5))
    move = _move_pct(candles, lookback)
    if move > -abs(min_drop):
        return None
    patterns = list(cfg.get("patterns") or ["hammer", "long_lower_shadow"])
    scores, params = _pattern_scores(config)
    # 锤子要求更长下影：可覆盖 params
    hammer_params = dict(params.get("hammer") or {})
    hammer_params.setdefault(
        "min_lower_shadow_body_ratio",
        float(cfg.get("min_lower_shadow_body_ratio", 2.5)),
    )
    params = {**params, "hammer": hammer_params}
    hits = detect_patterns(candles, patterns, scores, params)
    bull = [h for h in hits if h.direction == "bull" and h.pattern_id in patterns]
    if not bull:
        return None
    ok, why = allow_long(
        entry_candles=candles,
        trend_candles=trend_candles,
        config=config,
        style="scalp",
    )
    if not ok:
        return None
    if _scalp_blocked_by_ma(candles, side="LONG", config=config):
        return None
    pat = bull[0].pattern_id
    return ScalpIntent(
        side="LONG",
        reason=f"急跌{move:.1f}%后{pat}反弹(快进快出)",
        alert_type="FUT_SCALP_REBOUND",
        score=min(88.0, 62.0 + abs(move)),
        max_hold_hours=float(cfg.get("max_hold_hours", 4)),
        size_mult=float(cfg.get("size_mult", 0.6)),
        pattern_id=pat,
    )


def detect_exhaustion_short(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    trend_candles: list[Candle] | None = None,
) -> ScalpIntent | None:
    """快速拉升后顶部拒收 → 短线回撤做空。"""
    root = _scalp_cfg(config)
    if not root.get("enabled", True):
        return None
    cfg = root.get("exhaustion_short") or {}
    if not cfg.get("enabled", True):
        return None
    lookback = int(cfg.get("lookback_bars", 6))
    min_rally = float(cfg.get("min_rally_pct", 5))
    move = _move_pct(candles, lookback)
    if move < abs(min_rally):
        return None
    patterns = list(
        cfg.get("patterns")
        or ["shooting_star", "long_upper_shadow", "dark_cloud_cover"]
    )
    scores, params = _pattern_scores(config)
    hits = detect_patterns(candles, patterns, scores, params)
    bear = [h for h in hits if h.direction == "bear" and h.pattern_id in patterns]
    if not bear:
        return None
    ok, why = allow_short(
        entry_candles=candles,
        trend_candles=trend_candles,
        config=config,
        style="scalp",
    )
    if not ok:
        return None
    if _scalp_blocked_by_ma(candles, side="SHORT", config=config):
        return None
    pat = bear[0].pattern_id
    return ScalpIntent(
        side="SHORT",
        reason=f"急拉{move:+.1f}%后{pat}回撤空(快进快出)",
        alert_type="FUT_SCALP_EXHAUST",
        score=min(88.0, 62.0 + abs(move)),
        max_hold_hours=float(cfg.get("max_hold_hours", 4)),
        size_mult=float(cfg.get("size_mult", 0.6)),
        pattern_id=pat,
    )


def evaluate_scalp_intents(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    trend_candles: list[Candle] | None = None,
) -> list[ScalpIntent]:
    out: list[ScalpIntent] = []
    long_i = detect_rebound_long(candles, config, trend_candles=trend_candles)
    short_i = detect_exhaustion_short(candles, config, trend_candles=trend_candles)
    if long_i and short_i:
        # 同时出现取分高；风险厌恶时宁可不做
        if abs(long_i.score - short_i.score) < 1e-6:
            return []
        return [long_i if long_i.score > short_i.score else short_i]
    if long_i:
        out.append(long_i)
    if short_i:
        out.append(short_i)
    return out
