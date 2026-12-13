"""多周期趋势与风险厌恶过滤。

原则：保住本金优先；只吃趋势中段（不吃开头、不吃结尾）。
4h 定大趋势，1h 找点位；禁止顶部做多、底部开空。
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


def _mid_trend_cfg(config: dict[str, Any]) -> dict[str, Any]:
    pm = (config.get("trading") or {}).get("profit_management") or {}
    return pm.get("mid_trend") or {}


def mid_trend_entry_ok(
    *,
    side: Literal["LONG", "SHORT"],
    entry_candles: list[Candle],
    trend_candles: list[Candle] | None,
    config: dict[str, Any],
) -> tuple[bool, str]:
    """只吃趋势中段：太早（刚启动）/ 太晚（末端延伸）都拒绝。"""
    cfg = _mid_trend_cfg(config)
    if not cfg.get("enabled", True):
        return True, ""
    htf_bars = trend_candles or entry_candles
    period = int(_mtf_cfg(config).get("trend_ma_period", 25))
    kind = str(_mtf_cfg(config).get("trend_ma_kind", "sma"))
    if len(htf_bars) < period + 5 or len(entry_candles) < 20:
        return False, "中段过滤K线不足"

    htf_closes = np.array([c.close for c in htf_bars], dtype=float)
    mid = ma_line(htf_closes, period, kind=kind)
    if np.isnan(mid[-1]):
        return False, "中段过滤均线无效"
    price = float(htf_closes[-1])
    ma = float(mid[-1])
    if ma <= 0 or price <= 0:
        return False, "中段过滤价格无效"

    # 趋势持续根数：价在均线「正确一侧」连续多久
    min_bars = int(cfg.get("min_htf_bars_in_trend", 3))
    side_u = str(side).upper()
    streak = 0
    for i in range(1, len(mid) + 1):
        m = mid[-i]
        p = htf_closes[-i]
        if np.isnan(m):
            break
        ok = (p >= m) if side_u == "LONG" else (p <= m)
        if not ok:
            break
        streak += 1
    if streak < min_bars:
        return False, f"趋势过早(连续{streak}<{min_bars}根)不吃开头"

    # 末端：相对 HTF MA 延伸过大
    ext_pct = (price / ma - 1.0) * 100.0 if side_u == "LONG" else (ma / price - 1.0) * 100.0
    max_ext = float(cfg.get("max_extension_from_ma_pct", 4.0))
    if ext_pct > max_ext:
        return False, f"趋势末端延伸{ext_pct:.1f}%>{max_ext:g}%不吃结尾"

    # 1h 波段位置：离近期摆动极值太近=开头，太远=结尾
    lookback = int(cfg.get("swing_lookback", 24))
    window = entry_candles[-lookback:] if len(entry_candles) >= lookback else entry_candles
    highs = [float(c.high) for c in window if c.high]
    lows = [float(c.low) for c in window if c.low]
    px = float(entry_candles[-1].close)
    if highs and lows and px > 0:
        lo, hi = min(lows), max(highs)
        span = hi - lo
        if span > 0:
            if side_u == "LONG":
                lift = (px - lo) / span * 100.0
            else:
                lift = (hi - px) / span * 100.0
            min_lift = float(cfg.get("min_swing_progress_pct", 20))
            max_lift = float(cfg.get("max_swing_progress_pct", 75))
            if lift < min_lift:
                return False, f"波段过早({lift:.0f}%<{min_lift:g}%)不吃开头"
            if lift > max_lift:
                return False, f"波段过晚({lift:.0f}%>{max_lift:g}%)不吃结尾"
    return True, "mid_trend"


def allow_long(
    *,
    entry_candles: list[Candle],
    trend_candles: list[Candle] | None,
    config: dict[str, Any],
    style: str = "structure",
) -> tuple[bool, str]:
    """风险厌恶：顶部不做多；结构单须对齐 4h 上行；只要中段。"""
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
    mid_ok, mid_why = mid_trend_entry_ok(
        side="LONG",
        entry_candles=entry_candles,
        trend_candles=trend_candles,
        config=config,
    )
    if not mid_ok:
        return False, mid_why
    return True, htf


def allow_short(
    *,
    entry_candles: list[Candle],
    trend_candles: list[Candle] | None,
    config: dict[str, Any],
    style: str = "structure",
) -> tuple[bool, str]:
    """风险厌恶：底部不开空；结构单须对齐 4h 下行；只要中段。"""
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
    mid_ok, mid_why = mid_trend_entry_ok(
        side="SHORT",
        entry_candles=entry_candles,
        trend_candles=trend_candles,
        config=config,
    )
    if not mid_ok:
        return False, mid_why
    return True, htf
