"""技术指标计算。"""

from __future__ import annotations

from typing import Any

import numpy as np

from core.models import Candle


def detect_ema_death_cross(
    closes: np.ndarray,
    *,
    fast_period: int = 20,
    slow_period: int = 50,
    skip_forming_bar: bool = False,
) -> bool:
    """收盘价下穿 EMA50，且 EMA20 下穿 EMA50（前一根 vs 当前根）。"""
    if skip_forming_bar:
        i, j = -3, -2
        need = slow_period + 3
    else:
        i, j = -2, -1
        need = slow_period + 2
    if len(closes) < need:
        return False
    ema_fast = ema(closes, fast_period)
    ema_slow = ema(closes, slow_period)
    prev_close = float(closes[i])
    curr_close = float(closes[j])
    prev_fast = float(ema_fast[i])
    curr_fast = float(ema_fast[j])
    prev_slow = float(ema_slow[i])
    curr_slow = float(ema_slow[j])
    price_cross_down = prev_close >= prev_slow and curr_close < curr_slow
    ema_cross_down = prev_fast >= prev_slow and curr_fast < curr_slow
    return price_cross_down and ema_cross_down


def detect_ema_golden_cross(
    closes: np.ndarray,
    *,
    fast_period: int = 20,
    slow_period: int = 50,
    skip_forming_bar: bool = False,
) -> bool:
    """收盘价上穿慢线，且快线上穿慢线（金叉）。"""
    if skip_forming_bar:
        i, j = -3, -2
        need = slow_period + 3
    else:
        i, j = -2, -1
        need = slow_period + 2
    if len(closes) < need:
        return False
    ema_fast = ema(closes, fast_period)
    ema_slow = ema(closes, slow_period)
    prev_close = float(closes[i])
    curr_close = float(closes[j])
    prev_fast = float(ema_fast[i])
    curr_fast = float(ema_fast[j])
    prev_slow = float(ema_slow[i])
    curr_slow = float(ema_slow[j])
    price_cross_up = prev_close <= prev_slow and curr_close > curr_slow
    ema_cross_up = prev_fast <= prev_slow and curr_fast > curr_slow
    return price_cross_up and ema_cross_up


def fibonacci_retracement_levels(
    candles: list[Candle],
    *,
    lookback_bars: int = 48,
    levels: list[float] | None = None,
) -> dict[str, Any] | None:
    """基于近 lookback 波段高低点计算回撤位。

    若近端更接近高点（回撤中），按高→低算支撑位；更接近低点则按低→高算阻力位。
    """
    if len(candles) < max(10, lookback_bars // 2):
        return None
    window = candles[-lookback_bars:] if len(candles) >= lookback_bars else candles
    hi = max(c.high for c in window)
    lo = min(c.low for c in window)
    if hi <= lo:
        return None
    price = float(window[-1].close)
    span = hi - lo
    lvl = levels or [0.236, 0.382, 0.5, 0.618, 0.786]
    # 当前更靠近高点 → 下行回撤看支撑；更靠近低点 → 上行回撤看阻力
    near_high = (hi - price) <= (price - lo)
    out_levels: dict[str, float] = {}
    for r in lvl:
        if near_high:
            out_levels[f"{r:g}"] = hi - span * r
        else:
            out_levels[f"{r:g}"] = lo + span * r
    return {
        "swing_high": hi,
        "swing_low": lo,
        "near_high": near_high,
        "levels": out_levels,
        "price": price,
    }


def nearest_fib_touch(
    candles: list[Candle],
    *,
    lookback_bars: int = 48,
    levels: list[float] | None = None,
    tolerance_pct: float = 0.4,
) -> dict[str, Any] | None:
    """现价贴近斐波那契位时返回触碰信息（支撑 bounce / 阻力 reject）。"""
    fib = fibonacci_retracement_levels(
        candles, lookback_bars=lookback_bars, levels=levels
    )
    if not fib:
        return None
    price = float(fib["price"])
    best: tuple[float, str, float] | None = None  # dist_pct, level_key, level_price
    for key, lvl_price in fib["levels"].items():
        if lvl_price <= 0:
            continue
        dist = abs(price - lvl_price) / lvl_price * 100
        if dist <= tolerance_pct and (best is None or dist < best[0]):
            best = (dist, key, float(lvl_price))
    if not best:
        return None
    # 下行波段中贴近位 → 支撑；上行波段贴近位 → 阻力
    kind = "support" if fib["near_high"] else "resistance"
    return {
        "kind": kind,
        "level": best[1],
        "level_price": best[2],
        "distance_pct": best[0],
        "swing_high": fib["swing_high"],
        "swing_low": fib["swing_low"],
    }


def volume_ma(candles: list[Candle], period: int = 20) -> float | None:
    if len(candles) < period:
        return None
    window = candles[-period:]
    return sum(c.volume for c in window) / period


def detect_dry_up_rise(
    candles: list[Candle],
    *,
    lookback: int = 5,
    vol_ma_period: int = 20,
    max_vol_ratio: float = 0.7,
    min_price_change_pct: float = 1.5,
) -> bool:
    """无量上涨：近 lookback 收涨，但成交量低于均量 → 常见见顶信号。"""
    if len(candles) < max(lookback + 1, vol_ma_period):
        return False
    start = candles[-(lookback + 1)].close
    end = candles[-1].close
    if start <= 0:
        return False
    chg = (end - start) / start * 100
    if chg < min_price_change_pct:
        return False
    vma = volume_ma(candles[:-1] if len(candles) > vol_ma_period else candles, vol_ma_period)
    if not vma or vma <= 0:
        return False
    recent_vol = sum(c.volume for c in candles[-lookback:]) / lookback
    return recent_vol / vma <= max_vol_ratio


def detect_shrink_decline(
    candles: list[Candle],
    *,
    lookback: int = 5,
    vol_ma_period: int = 20,
    max_vol_ratio: float = 0.7,
    min_price_change_pct: float = 1.5,
) -> bool:
    """缩量下跌：近 lookback 收跌且量能萎缩 → 常见见底信号。"""
    if len(candles) < max(lookback + 1, vol_ma_period):
        return False
    start = candles[-(lookback + 1)].close
    end = candles[-1].close
    if start <= 0:
        return False
    chg = (end - start) / start * 100
    if chg > -min_price_change_pct:
        return False
    vma = volume_ma(candles[:-1] if len(candles) > vol_ma_period else candles, vol_ma_period)
    if not vma or vma <= 0:
        return False
    recent_vol = sum(c.volume for c in candles[-lookback:]) / lookback
    return recent_vol / vma <= max_vol_ratio


def ema(values: np.ndarray, period: int) -> np.ndarray:
    if len(values) == 0:
        return np.array([])
    alpha = 2 / (period + 1)
    out = np.empty(len(values))
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def sma(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan)
    if n < period or period <= 0:
        return out
    csum = np.cumsum(values, dtype=float)
    out[period - 1 :] = (csum[period - 1 :] - np.concatenate(([0.0], csum[:-period]))) / period
    return out


def ma_line(values: np.ndarray, period: int, *, kind: str = "sma") -> np.ndarray:
    return ema(values, period) if str(kind).lower() == "ema" else sma(values, period)


def ma_slope_pct(ma: np.ndarray, lookback: int = 5) -> float | None:
    if len(ma) < lookback + 1:
        return None
    a = float(ma[-(lookback + 1)])
    b = float(ma[-1])
    if np.isnan(a) or np.isnan(b) or a == 0:
        return None
    return (b - a) / abs(a) * 100


def is_uptrend_by_ma(
    closes: np.ndarray,
    *,
    period: int = 25,
    kind: str = "sma",
    slope_lookback: int = 5,
    min_slope_pct: float = 0.0,
    align_periods: list[int] | None = None,
) -> bool:
    """上升趋势：价在 MA25 上方且均线向上；可选三均线多头排列。"""
    if len(closes) < period + slope_lookback + 1:
        return False
    mid = ma_line(closes, period, kind=kind)
    price = float(closes[-1])
    m = float(mid[-1])
    if np.isnan(m) or price < m:
        return False
    slope = ma_slope_pct(mid, slope_lookback)
    if slope is None or slope < min_slope_pct:
        return False
    periods = align_periods or []
    if len(periods) >= 3:
        f, a, s = (ma_line(closes, int(p), kind=kind) for p in periods[:3])
        if any(np.isnan(x[-1]) for x in (f, a, s)):
            return False
        if not (float(f[-1]) >= float(a[-1]) >= float(s[-1])):
            return False
    return True


def is_downtrend_by_ma(
    closes: np.ndarray,
    *,
    period: int = 25,
    kind: str = "sma",
    slope_lookback: int = 5,
    max_slope_pct: float = 0.0,
    align_periods: list[int] | None = None,
) -> bool:
    """下跌趋势：价在 MA25 下方或均线向下；可选三均线空头排列。"""
    if len(closes) < period + slope_lookback + 1:
        return False
    mid = ma_line(closes, period, kind=kind)
    price = float(closes[-1])
    m = float(mid[-1])
    if np.isnan(m):
        return False
    slope = ma_slope_pct(mid, slope_lookback)
    bear_price = price < m
    bear_slope = slope is not None and slope <= max_slope_pct
    aligned = False
    periods = align_periods or []
    if len(periods) >= 3:
        f, a, s = (ma_line(closes, int(p), kind=kind) for p in periods[:3])
        if not any(np.isnan(x[-1]) for x in (f, a, s)):
            aligned = float(f[-1]) <= float(a[-1]) <= float(s[-1])
    return bool((bear_price and bear_slope) or aligned)


def detect_ma_pullback_hold(
    candles: list[Candle],
    *,
    period: int = 25,
    kind: str = "sma",
    touch_tol_pct: float = 1.2,
    break_tol_pct: float = 0.15,
) -> dict[str, Any] | None:
    """上升趋势中回撤至 MA 附近但收盘未有效跌破 → 支撑位做多结构。"""
    if len(candles) < period + 6:
        return None
    closes = np.array([c.close for c in candles], dtype=float)
    mid = ma_line(closes, period, kind=kind)
    if np.isnan(mid[-1]):
        return None
    # 至少：价在均线上方（或轻微刺穿后收回），均线不向下
    slope = ma_slope_pct(mid, 5)
    if slope is None or slope < 0:
        return None
    ma_v = float(mid[-1])
    if ma_v <= 0:
        return None
    cur = candles[-1]
    dist_close = (float(cur.close) - ma_v) / ma_v * 100
    dist_low = (float(cur.low) - ma_v) / ma_v * 100
    # 贴近：收盘在均线上方附近，或下影触及均线
    near = (-break_tol_pct <= dist_close <= touch_tol_pct) or (
        dist_low <= touch_tol_pct and dist_close >= -break_tol_pct
    )
    # 允许下影短暂刺穿，但收盘不得有效跌破
    held = float(cur.close) >= ma_v * (1 - break_tol_pct / 100)
    if not (near and held):
        return None
    return {
        "ma": ma_v,
        "distance_pct": dist_close,
        "period": period,
        "kind": kind,
    }


def detect_ma25_hold_at_ma99(
    candles: list[Candle],
    *,
    fast_period: int = 25,
    slow_period: int = 99,
    kind: str = "sma",
    approach_tol_pct: float = 1.5,
    break_tol_pct: float = 0.25,
    approach_lookback: int = 8,
) -> dict[str, Any] | None:
    """上升趋势中：MA25 回踩 MA99 附近且未有效跌破 → 做多结构。

    条件：快线在慢线上方（或仅轻微刺穿后收回）；近期间距收窄（回踩）；
    当前间距落在 approach_tol 内；收盘判定未有效跌破慢线。
    """
    need = max(fast_period, slow_period) + approach_lookback + 2
    if len(candles) < need:
        return None
    closes = np.array([c.close for c in candles], dtype=float)
    fast = ma_line(closes, fast_period, kind=kind)
    slow = ma_line(closes, slow_period, kind=kind)
    if np.isnan(fast[-1]) or np.isnan(slow[-1]):
        return None
    f_now, s_now = float(fast[-1]), float(slow[-1])
    if s_now <= 0:
        return None
    # 未有效跌破：快线仍在慢线上方（允许 break_tol 内轻微刺穿）
    if f_now < s_now * (1 - break_tol_pct / 100):
        return None
    gap_now = (f_now - s_now) / s_now * 100
    if gap_now > approach_tol_pct:
        return None
    # 回踩：lookback 前快线明显高于慢线，间距收窄
    idx = -(approach_lookback + 1)
    if np.isnan(fast[idx]) or np.isnan(slow[idx]) or float(slow[idx]) <= 0:
        return None
    gap_prev = (float(fast[idx]) - float(slow[idx])) / float(slow[idx]) * 100
    if gap_prev < gap_now - 0.05:
        # 间距在扩大而非回踩
        return None
    if gap_prev < 0.15 and gap_now < 0.15:
        # 一直粘合，不算回踩
        return None
    return {
        "fast_ma": f_now,
        "slow_ma": s_now,
        "gap_pct": gap_now,
        "gap_prev_pct": gap_prev,
        "fast_period": fast_period,
        "slow_period": slow_period,
        "kind": kind,
    }


def detect_ma25_reject_at_ma99(
    candles: list[Candle],
    *,
    fast_period: int = 25,
    slow_period: int = 99,
    kind: str = "sma",
    approach_tol_pct: float = 1.5,
    break_tol_pct: float = 0.25,
    approach_lookback: int = 8,
) -> dict[str, Any] | None:
    """下跌趋势中：MA25 向上接近 MA99 附近但未有效突破 → 做空结构。

    条件：快线在慢线下方（或仅轻微刺穿后压回）；近期间距收窄（上抽）；
    当前间距落在 approach_tol 内；收盘判定未有效突破慢线。
    """
    need = max(fast_period, slow_period) + approach_lookback + 2
    if len(candles) < need:
        return None
    closes = np.array([c.close for c in candles], dtype=float)
    fast = ma_line(closes, fast_period, kind=kind)
    slow = ma_line(closes, slow_period, kind=kind)
    if np.isnan(fast[-1]) or np.isnan(slow[-1]):
        return None
    f_now, s_now = float(fast[-1]), float(slow[-1])
    if s_now <= 0:
        return None
    # 未有效突破：快线仍在慢线下方（允许 break_tol 内轻微刺穿）
    if f_now > s_now * (1 + break_tol_pct / 100):
        return None
    gap_now = (s_now - f_now) / s_now * 100
    if gap_now > approach_tol_pct:
        return None
    idx = -(approach_lookback + 1)
    if np.isnan(fast[idx]) or np.isnan(slow[idx]) or float(slow[idx]) <= 0:
        return None
    gap_prev = (float(slow[idx]) - float(fast[idx])) / float(slow[idx]) * 100
    if gap_prev < gap_now - 0.05:
        # 间距在扩大（快线继续远离慢线下方），非上抽接近
        return None
    if gap_prev < 0.15 and gap_now < 0.15:
        return None
    return {
        "fast_ma": f_now,
        "slow_ma": s_now,
        "gap_pct": gap_now,
        "gap_prev_pct": gap_prev,
        "fast_period": fast_period,
        "slow_period": slow_period,
        "kind": kind,
    }


def detect_ma_breakdown(
    candles: list[Candle],
    *,
    period: int = 25,
    kind: str = "sma",
    confirm_close: bool = True,
) -> dict[str, Any] | None:
    """K 线向下跌破 MA（前收在上、今收在下）。"""
    if len(candles) < period + 2:
        return None
    closes = np.array([c.close for c in candles], dtype=float)
    mid = ma_line(closes, period, kind=kind)
    if np.isnan(mid[-1]) or np.isnan(mid[-2]):
        return None
    prev_ma, cur_ma = float(mid[-2]), float(mid[-1])
    prev_c, cur_c = float(closes[-2]), float(closes[-1])
    if prev_ma <= 0 or cur_ma <= 0:
        return None
    crossed = prev_c >= prev_ma and cur_c < cur_ma
    if not crossed:
        return None
    if confirm_close and cur_c >= cur_ma:
        return None
    return {
        "ma": cur_ma,
        "break_pct": (cur_ma - cur_c) / cur_ma * 100,
        "period": period,
        "kind": kind,
    }


def detect_triple_ma_cross_down(
    candles: list[Candle],
    *,
    periods: list[int] | tuple[int, ...] = (7, 25, 99),
    kind: str = "sma",
    min_break_pct: float = 0.15,
    max_stack_pct: float = 2.5,
) -> dict[str, Any] | None:
    """1h 做空点：K 线向下穿过 MA7/25/99。

    前收站在三线最高点之上，今收跌破三线最低点之下；
    三线间距不过宽（否则单根「穿三线」过滥），破幅达最小阈值。
    """
    pers = [int(p) for p in periods[:3]]
    if len(pers) < 3:
        return None
    need = max(pers) + 2
    if len(candles) < need:
        return None
    closes = np.array([c.close for c in candles], dtype=float)
    lines = [ma_line(closes, p, kind=kind) for p in pers]
    if any(np.isnan(line[-1]) or np.isnan(line[-2]) for line in lines):
        return None
    mas_now = [float(line[-1]) for line in lines]
    mas_prev = [float(line[-2]) for line in lines]
    if any(m <= 0 for m in mas_now + mas_prev):
        return None
    prev_c = float(closes[-2])
    cur_c = float(closes[-1])
    max_now = max(mas_now)
    min_now = min(mas_now)
    max_prev = max(mas_prev)
    mid_stack = (max_now + min_now) / 2.0
    if mid_stack <= 0:
        return None
    stack_pct = (max_now - min_now) / mid_stack * 100.0
    if stack_pct > float(max_stack_pct):
        return None
    # 今收必须压在三线之下
    if not all(cur_c < m for m in mas_now):
        return None
    # 严格从上方穿过：前收在最高线之上
    if prev_c < max_prev:
        return None
    break_pct = (min_now - cur_c) / min_now * 100.0
    if break_pct < float(min_break_pct):
        return None
    return {
        "periods": pers,
        "mas": {str(p): mas_now[i] for i, p in enumerate(pers)},
        "max_ma": max_now,
        "min_ma": min_now,
        "stack_pct": stack_pct,
        "break_pct": break_pct,
        "kind": kind,
        "direction": "down",
    }


def detect_triple_ma_cross_up(
    candles: list[Candle],
    *,
    periods: list[int] | tuple[int, ...] = (7, 25, 99),
    kind: str = "sma",
    min_break_pct: float = 0.15,
    max_stack_pct: float = 2.5,
) -> dict[str, Any] | None:
    """1h 做多点：K 线向上穿过 MA7/25/99。

    前收压在三线最低点之下，今收站上三线最高点之上；
    三线间距不过宽，突破幅度达最小阈值。
    """
    pers = [int(p) for p in periods[:3]]
    if len(pers) < 3:
        return None
    need = max(pers) + 2
    if len(candles) < need:
        return None
    closes = np.array([c.close for c in candles], dtype=float)
    lines = [ma_line(closes, p, kind=kind) for p in pers]
    if any(np.isnan(line[-1]) or np.isnan(line[-2]) for line in lines):
        return None
    mas_now = [float(line[-1]) for line in lines]
    mas_prev = [float(line[-2]) for line in lines]
    if any(m <= 0 for m in mas_now + mas_prev):
        return None
    prev_c = float(closes[-2])
    cur_c = float(closes[-1])
    max_now = max(mas_now)
    min_now = min(mas_now)
    min_prev = min(mas_prev)
    mid_stack = (max_now + min_now) / 2.0
    if mid_stack <= 0:
        return None
    stack_pct = (max_now - min_now) / mid_stack * 100.0
    if stack_pct > float(max_stack_pct):
        return None
    if not all(cur_c > m for m in mas_now):
        return None
    if prev_c > min_prev:
        return None
    break_pct = (cur_c - max_now) / max_now * 100.0
    if break_pct < float(min_break_pct):
        return None
    return {
        "periods": pers,
        "mas": {str(p): mas_now[i] for i, p in enumerate(pers)},
        "max_ma": max_now,
        "min_ma": min_now,
        "stack_pct": stack_pct,
        "break_pct": break_pct,
        "kind": kind,
        "direction": "up",
    }


def detect_ma_angles_expanding(
    closes: np.ndarray,
    *,
    periods: list[int] | tuple[int, ...] = (7, 25, 99),
    kind: str = "sma",
    lookback: int = 3,
    min_expand_pct: float = 0.05,
) -> dict[str, Any] | None:
    """三根均线开口扩大（空头：快<中<慢，间距随时间变大）。"""
    if len(periods) < 3:
        return None
    need = max(periods) + lookback + 1
    if len(closes) < need:
        return None
    lines = [ma_line(closes, int(p), kind=kind) for p in periods[:3]]
    if any(np.isnan(line[-1]) or np.isnan(line[-(lookback + 1)]) for line in lines):
        return None
    fast, mid, slow = lines
    # 当前空头排列
    if not (float(fast[-1]) < float(mid[-1]) < float(slow[-1])):
        return None
    gap_fast_mid_now = float(mid[-1]) - float(fast[-1])
    gap_mid_slow_now = float(slow[-1]) - float(mid[-1])
    gap_fast_mid_prev = float(mid[-(lookback + 1)]) - float(fast[-(lookback + 1)])
    gap_mid_slow_prev = float(slow[-(lookback + 1)]) - float(mid[-(lookback + 1)])
    if gap_fast_mid_prev <= 0 or gap_mid_slow_prev <= 0:
        return None
    expand_fm = (gap_fast_mid_now - gap_fast_mid_prev) / gap_fast_mid_prev * 100
    expand_ms = (gap_mid_slow_now - gap_mid_slow_prev) / gap_mid_slow_prev * 100
    if expand_fm < min_expand_pct or expand_ms < min_expand_pct:
        return None
    return {
        "periods": list(periods[:3]),
        "expand_fast_mid_pct": expand_fm,
        "expand_mid_slow_pct": expand_ms,
    }


def ma_invalidated(
    candles: list[Candle],
    *,
    side: str,
    period: int = 25,
    kind: str = "sma",
    break_tol_pct: float = 0.3,
) -> bool:
    """支撑/压力位失效：多头收盘有效跌破 MA；空头收盘有效站回 MA 上方。"""
    if len(candles) < period + 1:
        return False
    closes = np.array([c.close for c in candles], dtype=float)
    mid = ma_line(closes, period, kind=kind)
    ma_v = float(mid[-1])
    if ma_v <= 0 or np.isnan(ma_v):
        return False
    px = float(closes[-1])
    side_u = str(side).upper()
    if side_u == "LONG":
        return px < ma_v * (1 - break_tol_pct / 100)
    if side_u == "SHORT":
        return px > ma_v * (1 + break_tol_pct / 100)
    return False


def rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    out = np.full(n, np.nan)
    if n < period + 1:
        return out
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))
    if avg_loss == 0:
        out[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100 - 100 / (1 + rs)
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            out[i + 1] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[i + 1] = 100 - 100 / (1 + rs)
    return out


def macd(
    closes: np.ndarray,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if len(closes) < slow + signal:
        n = len(closes)
        nan = np.full(n, np.nan)
        return nan, nan, nan
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    macd_line = ema_fast - ema_slow
    signal_line = ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def obv(candles: list[Candle]) -> np.ndarray:
    if not candles:
        return np.array([])
    values = [0.0]
    for i in range(1, len(candles)):
        prev, cur = candles[i - 1], candles[i]
        if cur.close > prev.close:
            values.append(values[-1] + cur.volume)
        elif cur.close < prev.close:
            values.append(values[-1] - cur.volume)
        else:
            values.append(values[-1])
    return np.array(values)


def pct_change(open_price: float, close_price: float) -> float:
    if open_price <= 0:
        return 0.0
    return (close_price - open_price) / open_price * 100


def window_change(candles: list[Candle], n: int) -> float:
    if len(candles) < n:
        return 0.0
    window = candles[-n:]
    return pct_change(window[0].open, window[-1].close)


def volume_ratio(candles: list[Candle], n: int, baseline_mult: int = 12) -> float:
    if len(candles) < n + 1:
        return 0.0
    window = candles[-n:]
    baseline = candles[-(n * baseline_mult) : -n] if len(candles) > n * baseline_mult else candles[:-n]
    window_vol = sum(c.volume for c in window)
    if not baseline:
        return 0.0
    baseline_avg = sum(c.volume for c in baseline) / len(baseline)
    baseline_for_window = baseline_avg * n
    return window_vol / baseline_for_window if baseline_for_window > 0 else 0.0


def rolling_24h_stats(candles: list[Candle], interval_minutes: int = 5) -> tuple[float, float, float, float]:
    """返回 change_24h_pct, quote_volume_24h, high, low"""
    bars_24h = max(1, int(24 * 60 / interval_minutes))
    window = candles[-bars_24h:] if len(candles) >= bars_24h else candles
    if not window:
        return 0.0, 0.0, 0.0, 0.0
    open_p = window[0].open
    close_p = window[-1].close
    high = max(c.high for c in window)
    low = min(c.low for c in window)
    quote_vol = sum(c.quote_volume for c in window)
    change = pct_change(open_p, close_p)
    return change, quote_vol, high, low
