"""多周期趋势与风险厌恶过滤。

原则：保住本金优先。4h 定大趋势，1h 找点位；禁止顶部做多、底部开空。
"""

from __future__ import annotations

from typing import Any, Literal

import numpy as np

from core.indicators import is_downtrend_by_ma, is_uptrend_by_ma, ma_line, ma_slope_pct
from core.models import Candle
from core.patterns.builtin import detect_patterns

Trend = Literal["UP", "DOWN", "RANGE"]


def _mtf_cfg(config: dict[str, Any]) -> dict[str, Any]:
    return (config.get("trading") or {}).get("mtf") or {}


def classify_htf_trend(
    candles: list[Candle],
    *,
    period: int = 25,
    kind: str = "sma",
    slope_lookback: int = 5,
) -> Trend:
    """用更高周期均线判定大趋势。"""
    if len(candles) < period + slope_lookback + 2:
        return "RANGE"
    closes = np.array([c.close for c in candles], dtype=float)
    up = is_uptrend_by_ma(
        closes, period=period, kind=kind, slope_lookback=slope_lookback, min_slope_pct=0.0
    )
    dn = is_downtrend_by_ma(
        closes,
        period=period,
        kind=kind,
        slope_lookback=slope_lookback,
        max_slope_pct=0.0,
        align_periods=[7, period, 99] if len(closes) >= 110 else None,
    )
    if up and not dn:
        return "UP"
    if dn and not up:
        return "DOWN"
    # 缓判：价相对 MA + 斜率
    mid = ma_line(closes, period, kind=kind)
    if np.isnan(mid[-1]):
        return "RANGE"
    slope = ma_slope_pct(mid, slope_lookback) or 0.0
    price = float(closes[-1])
    m = float(mid[-1])
    if price >= m and slope >= 0:
        return "UP"
    if price <= m and slope <= 0:
        return "DOWN"
    return "RANGE"


def _pattern_hit(
    candles: list[Candle],
    config: dict[str, Any],
    pattern_ids: list[str],
    *,
    direction: str,
) -> str | None:
    pat = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
    )
    hits = detect_patterns(
        candles,
        pattern_ids,
        pat.get("scores") or {},
        pat.get("params") or {},
    )
    for h in hits:
        if h.direction == direction and h.pattern_id in pattern_ids:
            return h.pattern_id
    return None


def top_rejection_pattern(candles: list[Candle], config: dict[str, Any]) -> str | None:
    """顶部拒收：长上影 / 流星 / 乌云盖顶等 → 禁止做多。"""
    ids = ["shooting_star", "long_upper_shadow", "dark_cloud_cover", "evening_star", "hanging_man"]
    return _pattern_hit(candles, config, ids, direction="bear")


def bottom_support_pattern(candles: list[Candle], config: dict[str, Any]) -> str | None:
    """底部承接：锤子 / 长下影 → 禁止做空。"""
    ids = ["hammer", "long_lower_shadow", "morning_star", "piercing_line", "inverted_hammer"]
    return _pattern_hit(candles, config, ids, direction="bull")


def allow_long(
    *,
    entry_candles: list[Candle],
    trend_candles: list[Candle] | None,
    config: dict[str, Any],
    style: str = "structure",
) -> tuple[bool, str]:
    """风险厌恶：顶部不做多；结构单须对齐 4h 上行（或 RANGE 谨慎允许）。"""
    mtf = _mtf_cfg(config)
    if not mtf.get("enabled", True):
        return True, ""
    if mtf.get("block_top_long", True):
        rej = top_rejection_pattern(entry_candles, config)
        if rej:
            return False, f"顶部拒收禁多({rej})"
    htf = classify_htf_trend(
        trend_candles or entry_candles,
        period=int(mtf.get("trend_ma_period", 25)),
        kind=str(mtf.get("trend_ma_kind", "sma")),
    )
    if style == "scalp":
        # 快反弹默认也不得逆 4h 大趋势（今日 SCALP_REBOUND 全亏）
        if htf == "DOWN" and not mtf.get("scalp_allow_against_htf", False):
            return False, "4h下跌禁多(含快反弹)"
        return True, htf
    # 结构单：默认要求 4h 明确上行；RANGE 也会出大量「开完即 MA 失效」
    if mtf.get("structure_require_htf_trend", True):
        if htf != "UP":
            return False, f"4h非上行禁结构做多({htf})"
    elif mtf.get("require_htf_align", True) and htf == "DOWN":
        return False, "4h下跌趋势禁结构做多"
    return True, htf


def allow_short(
    *,
    entry_candles: list[Candle],
    trend_candles: list[Candle] | None,
    config: dict[str, Any],
    style: str = "structure",
) -> tuple[bool, str]:
    """风险厌恶：底部不开空；结构单须对齐 4h 下行。"""
    mtf = _mtf_cfg(config)
    if not mtf.get("enabled", True):
        return True, ""
    if mtf.get("block_bottom_short", True):
        support = bottom_support_pattern(entry_candles, config)
        if support:
            return False, f"底部承接禁空({support})"
    htf = classify_htf_trend(
        trend_candles or entry_candles,
        period=int(mtf.get("trend_ma_period", 25)),
        kind=str(mtf.get("trend_ma_kind", "sma")),
    )
    if style == "scalp":
        if htf == "UP" and not mtf.get("scalp_allow_against_htf", False):
            return False, "4h上涨禁空(含快回撤空)"
        return True, htf
    if mtf.get("structure_require_htf_trend", True):
        if htf != "DOWN":
            return False, f"4h非下行禁结构做空({htf})"
    elif mtf.get("require_htf_align", True) and htf == "UP":
        return False, "4h上涨趋势禁结构做空"
    return True, htf
