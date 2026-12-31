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


def htf_classify_kwargs(
    config: dict[str, Any], *, side: Literal["LONG", "SHORT"] | None = None
) -> dict[str, Any]:
    mtf = _mtf_cfg(config)
    mode = str(mtf.get("htf_trend_mode", "ma99_side"))
    # 做多可单独用旧斜率模式（样本外更稳）；做空默认 MA99 站位
    if side == "LONG":
        mode = str(mtf.get("htf_long_mode") or mode)
    elif side == "SHORT":
        mode = str(mtf.get("htf_short_mode") or mode)
    return {
        "period": int(mtf.get("trend_ma_period", 99)),
        "kind": str(mtf.get("trend_ma_kind", "sma")),
        "mode": mode,
        "side_tol_pct": float(mtf.get("ma99_side_tol_pct", 0.15)),
    }


# 旧调用点仍走分边口径
_htf_classify_kwargs = htf_classify_kwargs


def classify_htf_trend(
    candles: list[Candle],
    *,
    period: int = 25,
    kind: str = "sma",
    slope_lookback: int = 5,
    mode: str | None = None,
    side_tol_pct: float = 0.15,
) -> Trend:
    """用更高周期均线判定大趋势。

    mode=ma99_side（默认推荐）：4h 相对 MA99 站位定趋势——
    收盘压在 MA99 下（无法突破）→ DOWN；站在 MA99 上 → UP。
    其它 mode 仍用 MA 斜率/排列（兼容旧逻辑）。
    """
    requested = (mode if mode is not None else "ma99_side").strip().lower()
    use_ma99 = requested in {"ma99", "ma99_side", "side", "binance_ma99"}
    # 显式旧模式：斜率/排列
    if requested in {"slope", "legacy", "ma25"}:
        use_ma99 = False
    closes = np.array([c.close for c in candles], dtype=float)
    # K 线不足算 MA99 时回退旧 MA25 斜率逻辑（period 也改回 25）
    slope_period = 25
    if use_ma99 and len(candles) < 99 + 2:
        use_ma99 = False
        slope_period = 25 if period >= 99 else max(7, int(period))
    elif not use_ma99:
        slope_period = max(7, int(period))
    if not use_ma99 and len(candles) < slope_period + slope_lookback + 2:
        return "RANGE"
    if use_ma99:
        mid = ma_line(closes, 99, kind=kind)
        if np.isnan(mid[-1]):
            return "RANGE"
        price = float(closes[-1])
        m = float(mid[-1])
        if m <= 0 or price <= 0:
            return "RANGE"
        tol = max(0.0, float(side_tol_pct)) / 100.0
        slope = ma_slope_pct(mid, slope_lookback)
        # 压在 MA99 下 = 空；站上 MA99 且 99 向上 = 多（避免仅站上就滥开）
        if price < m * (1.0 - tol) and (slope is None or slope <= 0.0):
            return "DOWN"
        if price > m * (1.0 + tol) and (slope is not None and slope >= 0.0):
            return "UP"
        if price < m * (1.0 - tol):
            return "DOWN"
        if price > m * (1.0 + tol):
            # 站上但 99 走平/向下：震荡，不开结构单
            return "RANGE"
        return "RANGE"

    up = is_uptrend_by_ma(
        closes,
        period=slope_period,
        kind=kind,
        slope_lookback=slope_lookback,
        min_slope_pct=0.0,
    )
    dn = is_downtrend_by_ma(
        closes,
        period=slope_period,
        kind=kind,
        slope_lookback=slope_lookback,
        max_slope_pct=0.0,
        align_periods=[7, slope_period, 99] if len(closes) >= 110 else None,
    )
    if up and not dn:
        return "UP"
    if dn and not up:
        return "DOWN"
    # 缓判：价相对 MA + 斜率
    mid = ma_line(closes, slope_period, kind=kind)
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
    mtf = _mtf_cfg(config)
    # 与 allow_long/short 同一套分边 mode，避免做多误走 MA99 中段口径
    mode = str(_htf_classify_kwargs(config, side=side)["mode"]).strip().lower()
    want_ma99 = mode in {"ma99", "ma99_side", "side", "binance_ma99"}
    period = 99 if want_ma99 else int(mtf.get("trend_ma_period", 25))
    if want_ma99 and len(htf_bars) < 99 + 5:
        # 样本不足时退回 MA25 中段度量，避免整段禁开
        period = 25
        mode = "slope"
    kind = str(mtf.get("trend_ma_kind", "sma"))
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
    ext_pct = (
        (price / ma - 1.0) * 100.0 if side_u == "LONG" else (ma / price - 1.0) * 100.0
    )
    max_ext = float(cfg.get("max_extension_from_ma_pct", 4.0))
    # MA99 模式下允许稍大的离线距离（99 本身更慢）
    if mode in {"ma99", "ma99_side", "side", "binance_ma99"}:
        max_ext = float(cfg.get("ma99_max_extension_from_ma_pct", max(max_ext, 6.0)))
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
        trend_candles or entry_candles, **_htf_classify_kwargs(config, side="LONG")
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
        trend_candles or entry_candles, **_htf_classify_kwargs(config, side="SHORT")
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


def alert_follow_long_ok(
    *,
    trend_candles: list[Candle],
    entry_candles: list[Candle] | None,
    config: dict[str, Any],
) -> tuple[bool, str]:
    """告警跟多：按做多 4h 口径确认，慢涨才开；缺 K 线时不跟泵。"""
    from core.alert_entry_context import alert_follow_entry_cfg

    entry = alert_follow_entry_cfg(config)
    require_up = bool(entry.get("require_htf_up", False))
    require_mid = bool(entry.get("require_mid_trend", False))
    block_down = bool(entry.get("htf_block_downtrend", True))
    if not (require_up or require_mid or block_down):
        return True, ""
    if len(trend_candles) < 30:
        if require_up or require_mid:
            return False, "htf_insufficient"
        return True, "htf_insufficient"
    trend = classify_htf_trend(
        trend_candles, **htf_classify_kwargs(config, side="LONG")
    )
    if require_up and trend != "UP":
        return False, f"4h非上行禁告警跟多({trend})"
    if block_down and trend == "DOWN":
        return False, f"4h下跌禁告警跟多({trend})"
    if require_mid:
        return allow_long(
            entry_candles=entry_candles or trend_candles,
            trend_candles=trend_candles,
            config=config,
            style="structure",
        )
    min_bars = int(entry.get("min_htf_bars_in_trend") or 0)
    max_ext = entry.get("max_extension_from_ma_pct")
    if min_bars > 0 or max_ext is not None:
        ok, why = _alert_follow_slow_rise(
            trend_candles,
            config,
            min_bars=min_bars,
            max_extension_pct=None if max_ext is None else float(max_ext),
        )
        if not ok:
            return False, why
    return True, trend


def _alert_follow_slow_rise(
    trend_candles: list[Candle],
    config: dict[str, Any],
    *,
    min_bars: int,
    max_extension_pct: float | None,
) -> tuple[bool, str]:
    """慢涨：4h 收盘连续站上做多均线，且未离均线过远。"""
    kw = htf_classify_kwargs(config, side="LONG")
    period = int(kw["period"])
    kind = str(kw["kind"])
    if len(trend_candles) < period + 5:
        return False, "慢涨确认K线不足"
    closes = np.array([c.close for c in trend_candles], dtype=float)
    mid = ma_line(closes, period, kind=kind)
    if np.isnan(mid[-1]) or float(mid[-1]) <= 0:
        return False, "慢涨均线无效"
    streak = 0
    for i in range(1, len(mid) + 1):
        m = mid[-i]
        if np.isnan(m) or closes[-i] < m:
            break
        streak += 1
    if min_bars > 0 and streak < min_bars:
        return False, f"慢涨未确认(连续{streak}<{min_bars}根)"
    if max_extension_pct is not None:
        ext = (float(closes[-1]) / float(mid[-1]) - 1.0) * 100.0
        if ext > float(max_extension_pct):
            return False, f"慢涨末端延伸{ext:.1f}%>{max_extension_pct:g}%"
    return True, "slow_rise"
