"""K 线形态插件（含币安常用高胜率反转/延续形态）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from core.models import Candle


@dataclass
class PatternResult:
    pattern_id: str
    score: float
    direction: str  # bull / bear


class PatternDetector(Protocol):
    pattern_id: str

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None: ...


def _param(params: dict[str, Any] | None, key: str, default: float | int) -> float | int:
    if not params or key not in params:
        return default
    return params[key]


def _body(c: Candle) -> float:
    return abs(c.close - c.open)


def _range(c: Candle) -> float:
    return c.high - c.low


def _bull_body(c: Candle) -> float:
    return c.close - c.open


def _is_bull(c: Candle) -> bool:
    return c.close > c.open


def _is_bear(c: Candle) -> bool:
    return c.close < c.open


def _upper_shadow(c: Candle) -> float:
    return c.high - max(c.open, c.close)


def _lower_shadow(c: Candle) -> float:
    return min(c.open, c.close) - c.low


def _mid_body(c: Candle) -> float:
    return (c.open + c.close) / 2.0


def _recent_trend(candles: list[Candle], lookback: int = 5) -> float:
    """正数偏多，负数偏空：用 lookback 根收盘变化百分比。"""
    if len(candles) < lookback + 1:
        return 0.0
    start = candles[-(lookback + 1)].close
    end = candles[-2].close if len(candles) >= 2 else candles[-1].close
    if start <= 0:
        return 0.0
    return (end - start) / start * 100.0


class BullishEngulfing:
    pattern_id = "bullish_engulfing"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 2:
            return None
        prev, cur = candles[-2], candles[-1]
        if not _is_bull(cur) or _is_bull(prev):
            return None
        if cur.open <= prev.close and cur.close >= prev.open:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class BearishEngulfing:
    pattern_id = "bearish_engulfing"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 2:
            return None
        prev, cur = candles[-2], candles[-1]
        if _is_bull(cur) or not _is_bull(prev):
            return None
        if cur.open >= prev.close and cur.close <= prev.open:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class Hammer:
    pattern_id = "hammer"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 2:
            return None
        cur = candles[-1]
        if _range(cur) <= 0:
            return None
        min_lower = float(_param(params, "min_lower_shadow_body_ratio", 2.0))
        max_upper = float(_param(params, "max_upper_shadow_body_ratio", 0.5))
        body = max(_body(cur), 1e-12)
        if _lower_shadow(cur) >= body * min_lower and _upper_shadow(cur) <= body * max_upper:
            # 底部锤子：要求近期偏弱
            trend = _recent_trend(candles, int(_param(params, "trend_lookback", 5)))
            max_trend = float(_param(params, "max_prior_trend_pct", 1.0))
            if trend <= max_trend:
                return PatternResult(self.pattern_id, 0, "bull")
        return None


class InvertedHammer:
    """底部倒锤线：长上影 + 小实体，出现在下跌后 → 看涨。"""

    pattern_id = "inverted_hammer"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        cur = candles[-1]
        if _range(cur) <= 0:
            return None
        min_upper = float(_param(params, "min_upper_shadow_body_ratio", 2.0))
        max_lower = float(_param(params, "max_lower_shadow_body_ratio", 0.5))
        body = max(_body(cur), 1e-12)
        if _upper_shadow(cur) < body * min_upper or _lower_shadow(cur) > body * max_lower:
            return None
        trend = _recent_trend(candles, int(_param(params, "trend_lookback", 5)))
        if trend > float(_param(params, "max_prior_trend_pct", -1.0)):
            return None
        return PatternResult(self.pattern_id, 0, "bull")


class HangingMan:
    """顶部吊颈线：形态同锤子，但出现在上涨后 → 看跌。"""

    pattern_id = "hanging_man"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        cur = candles[-1]
        if _range(cur) <= 0:
            return None
        min_lower = float(_param(params, "min_lower_shadow_body_ratio", 2.0))
        max_upper = float(_param(params, "max_upper_shadow_body_ratio", 0.5))
        body = max(_body(cur), 1e-12)
        if _lower_shadow(cur) < body * min_lower or _upper_shadow(cur) > body * max_upper:
            return None
        trend = _recent_trend(candles, int(_param(params, "trend_lookback", 5)))
        if trend < float(_param(params, "min_prior_trend_pct", 1.0)):
            return None
        return PatternResult(self.pattern_id, 0, "bear")


class ShootingStar:
    pattern_id = "shooting_star"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 2:
            return None
        cur = candles[-1]
        if _range(cur) <= 0:
            return None
        min_upper = float(_param(params, "min_upper_shadow_body_ratio", 2.0))
        max_lower = float(_param(params, "max_lower_shadow_body_ratio", 0.5))
        body = max(_body(cur), 1e-12)
        if _upper_shadow(cur) < body * min_upper or _lower_shadow(cur) > body * max_lower:
            return None
        trend = _recent_trend(candles, int(_param(params, "trend_lookback", 5)))
        min_trend = float(_param(params, "min_prior_trend_pct", 1.0))
        if trend < min_trend:
            return None
        return PatternResult(self.pattern_id, 0, "bear")


class LongUpperShadow:
    """长上影线（顶部拒收）→ 看跌。"""

    pattern_id = "long_upper_shadow"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        cur = candles[-1]
        rng = _range(cur)
        if rng <= 0:
            return None
        min_ratio = float(_param(params, "min_shadow_range_ratio", 0.6))
        max_body = float(_param(params, "max_body_range_ratio", 0.35))
        if _upper_shadow(cur) / rng >= min_ratio and _body(cur) / rng <= max_body:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class LongLowerShadow:
    """长下影线（底部承接）→ 看涨。"""

    pattern_id = "long_lower_shadow"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        cur = candles[-1]
        rng = _range(cur)
        if rng <= 0:
            return None
        min_ratio = float(_param(params, "min_shadow_range_ratio", 0.6))
        max_body = float(_param(params, "max_body_range_ratio", 0.35))
        if _lower_shadow(cur) / rng >= min_ratio and _body(cur) / rng <= max_body:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class DarkCloudCover:
    """乌云盖顶：前日阳线，今日高开后收在前日实体中点以下 → 看跌。"""

    pattern_id = "dark_cloud_cover"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 2:
            return None
        prev, cur = candles[-2], candles[-1]
        if not _is_bull(prev) or not _is_bear(cur):
            return None
        min_penetrate = float(_param(params, "min_penetration", 0.5))
        if cur.open < prev.close:
            return None
        mid = _mid_body(prev)
        penetrate = (prev.close - cur.close) / max(_body(prev), 1e-12)
        if cur.close < mid and penetrate >= min_penetrate:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class PiercingLine:
    """刺透形态：乌云盖顶的看涨对称。"""

    pattern_id = "piercing_line"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 2:
            return None
        prev, cur = candles[-2], candles[-1]
        if not _is_bear(prev) or not _is_bull(cur):
            return None
        min_penetrate = float(_param(params, "min_penetration", 0.5))
        if cur.open > prev.close:
            return None
        mid = _mid_body(prev)
        penetrate = (cur.close - prev.close) / max(_body(prev), 1e-12)
        if cur.close > mid and penetrate >= min_penetrate:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class MorningStar:
    """早晨之星：大阴 + 小实体 + 大阳收复 → 看涨。"""

    pattern_id = "morning_star"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        a, b, c = candles[-3], candles[-2], candles[-1]
        if not _is_bear(a) or not _is_bull(c):
            return None
        max_mid_body = float(_param(params, "max_mid_body_ratio", 0.5))
        if _body(b) > _body(a) * max_mid_body:
            return None
        if c.close < _mid_body(a):
            return None
        return PatternResult(self.pattern_id, 0, "bull")


class EveningStar:
    """黄昏之星：大阳 + 小实体 + 大阴跌破中点 → 看跌。"""

    pattern_id = "evening_star"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        a, b, c = candles[-3], candles[-2], candles[-1]
        if not _is_bull(a) or not _is_bear(c):
            return None
        max_mid_body = float(_param(params, "max_mid_body_ratio", 0.5))
        if _body(b) > _body(a) * max_mid_body:
            return None
        if c.close > _mid_body(a):
            return None
        return PatternResult(self.pattern_id, 0, "bear")


class ThreeWhiteSoldiers:
    """三白兵：三连阳线、短影线、开盘高于前收、实体高度接近、收盘递增。"""

    pattern_id = "three_white_soldiers"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        max_shadow = float(_param(params, "max_shadow_body_ratio", 0.25))
        max_body_ratio = float(_param(params, "max_body_size_ratio", 1.5))

        last3 = candles[-3:]
        if not all(_is_bull(c) for c in last3):
            return None

        bodies = [_bull_body(c) for c in last3]
        min_body, max_body = min(bodies), max(bodies)
        if min_body <= 0 or max_body / min_body > max_body_ratio:
            return None

        for c in last3:
            body = _bull_body(c)
            if _upper_shadow(c) > body * max_shadow:
                return None
            if _lower_shadow(c) > body * max_shadow:
                return None

        if not (last3[0].close < last3[1].close < last3[2].close):
            return None
        if last3[1].open <= last3[0].close or last3[2].open <= last3[1].close:
            return None

        return PatternResult(self.pattern_id, 0, "bull")


class ThreeBlackCrows:
    """三只乌鸦：三连阴对称。"""

    pattern_id = "three_black_crows"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        max_shadow = float(_param(params, "max_shadow_body_ratio", 0.25))
        max_body_ratio = float(_param(params, "max_body_size_ratio", 1.5))
        last3 = candles[-3:]
        if not all(_is_bear(c) for c in last3):
            return None
        bodies = [_body(c) for c in last3]
        min_body, max_body = min(bodies), max(bodies)
        if min_body <= 0 or max_body / min_body > max_body_ratio:
            return None
        for c in last3:
            body = _body(c)
            if _upper_shadow(c) > body * max_shadow or _lower_shadow(c) > body * max_shadow:
                return None
        if not (last3[0].close > last3[1].close > last3[2].close):
            return None
        if last3[1].open >= last3[0].close or last3[2].open >= last3[1].close:
            return None
        return PatternResult(self.pattern_id, 0, "bear")


class BreakoutHigh:
    pattern_id = "breakout_high"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 5))
        min_close_pos = float(_param(params, "min_close_position", 0.75))
        if len(candles) < lookback + 1:
            return None
        prev_high = max(c.high for c in candles[-(lookback + 1) : -1])
        cur = candles[-1]
        rng = _range(cur)
        if cur.close > prev_high and cur.close >= cur.high - rng * (1 - min_close_pos):
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class BreakdownLow:
    """跌破前低且收低位 → 看跌。"""

    pattern_id = "breakdown_low"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 5))
        max_close_pos = float(_param(params, "max_close_position", 0.25))
        if len(candles) < lookback + 1:
            return None
        prev_low = min(c.low for c in candles[-(lookback + 1) : -1])
        cur = candles[-1]
        rng = _range(cur)
        if rng <= 0:
            return None
        close_pos = (cur.close - cur.low) / rng
        if cur.close < prev_low and close_pos <= max_close_pos:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class DoubleTop:
    """M 顶：两峰接近，现价跌破颈线。"""

    pattern_id = "double_top"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 30))
        tol = float(_param(params, "peak_tolerance_pct", 1.5))
        min_sep = int(_param(params, "min_peak_separation", 3))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        highs = [c.high for c in window]
        # 找两个局部高点
        peaks: list[tuple[int, float]] = []
        for i in range(2, len(window) - 2):
            if highs[i] >= highs[i - 1] and highs[i] >= highs[i - 2] and highs[i] >= highs[i + 1] and highs[i] >= highs[i + 2]:
                peaks.append((i, highs[i]))
        if len(peaks) < 2:
            return None
        i1, p1 = peaks[-2]
        i2, p2 = peaks[-1]
        if i2 - i1 < min_sep:
            return None
        avg = (p1 + p2) / 2.0
        if avg <= 0 or abs(p1 - p2) / avg * 100 > tol:
            return None
        neck = min(c.low for c in window[i1 : i2 + 1])
        cur = window[-1].close
        if cur < neck:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class DoubleBottom:
    """W 底：两谷接近，现价突破颈线。"""

    pattern_id = "double_bottom"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 30))
        tol = float(_param(params, "trough_tolerance_pct", 1.5))
        min_sep = int(_param(params, "min_trough_separation", 3))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        troughs = _local_troughs(window)
        if len(troughs) < 2:
            return None
        i1, t1 = troughs[-2]
        i2, t2 = troughs[-1]
        if i2 - i1 < min_sep:
            return None
        avg = (t1 + t2) / 2.0
        if avg <= 0 or abs(t1 - t2) / avg * 100 > tol:
            return None
        neck = max(c.high for c in window[i1 : i2 + 1])
        cur = window[-1].close
        if cur > neck:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


def _local_peaks(window: list[Candle], wing: int = 2) -> list[tuple[int, float]]:
    highs = [c.high for c in window]
    peaks: list[tuple[int, float]] = []
    for i in range(wing, len(window) - wing):
        h = highs[i]
        if all(h >= highs[i - k] for k in range(1, wing + 1)) and all(
            h >= highs[i + k] for k in range(1, wing + 1)
        ):
            peaks.append((i, h))
    return peaks


def _local_troughs(window: list[Candle], wing: int = 2) -> list[tuple[int, float]]:
    lows = [c.low for c in window]
    troughs: list[tuple[int, float]] = []
    for i in range(wing, len(window) - wing):
        lo = lows[i]
        if all(lo <= lows[i - k] for k in range(1, wing + 1)) and all(
            lo <= lows[i + k] for k in range(1, wing + 1)
        ):
            troughs.append((i, lo))
    return troughs


def _linreg_slope(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 1e-12:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


class ThreeOutsideUp:
    """三外升：看涨吞没 + 第三根阳线收更高。"""

    pattern_id = "three_outside_up"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        a, b, c = candles[-3], candles[-2], candles[-1]
        if not _is_bear(a) or not _is_bull(b):
            return None
        if not (b.open <= a.close and b.close >= a.open):
            return None
        if not _is_bull(c) or c.close <= b.close:
            return None
        return PatternResult(self.pattern_id, 0, "bull")


class ThreeOutsideDown:
    """三外降：看跌吞没 + 第三根阴线收更低。"""

    pattern_id = "three_outside_down"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 3:
            return None
        a, b, c = candles[-3], candles[-2], candles[-1]
        if not _is_bull(a) or not _is_bear(b):
            return None
        if not (b.open >= a.close and b.close <= a.open):
            return None
        if not _is_bear(c) or c.close >= b.close:
            return None
        return PatternResult(self.pattern_id, 0, "bear")


class RisingThreeMethods:
    """上升三法：大阳 + 三根回落小K（落在首根振幅内）+ 再大阳收破首收。"""

    pattern_id = "rising_three_methods"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 5:
            return None
        min_body = float(_param(params, "min_body_range_ratio", 0.5))
        max_mid = float(_param(params, "max_mid_body_ratio", 0.55))
        d1, *mids, d5 = candles[-5:]
        r1 = _range(d1)
        if r1 <= 0 or not _is_bull(d1) or _body(d1) / r1 < min_body:
            return None
        if not _is_bull(d5) or _body(d5) / max(_range(d5), 1e-12) < min_body:
            return None
        if d5.close <= d1.close:
            return None
        for m in mids:
            if m.high > d1.high or m.low < d1.low:
                return None
            if _body(m) > _body(d1) * max_mid:
                return None
        return PatternResult(self.pattern_id, 0, "bull")


class FallingThreeMethods:
    """下降三法：大阴 + 三根反弹小K + 再大阴收破首收。"""

    pattern_id = "falling_three_methods"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        if len(candles) < 5:
            return None
        min_body = float(_param(params, "min_body_range_ratio", 0.5))
        max_mid = float(_param(params, "max_mid_body_ratio", 0.55))
        d1, *mids, d5 = candles[-5:]
        r1 = _range(d1)
        if r1 <= 0 or not _is_bear(d1) or _body(d1) / r1 < min_body:
            return None
        if not _is_bear(d5) or _body(d5) / max(_range(d5), 1e-12) < min_body:
            return None
        if d5.close >= d1.close:
            return None
        for m in mids:
            if m.high > d1.high or m.low < d1.low:
                return None
            if _body(m) > _body(d1) * max_mid:
                return None
        return PatternResult(self.pattern_id, 0, "bear")


class RisingFlag:
    """上升旗形：先急涨旗杆，再下行整理通道，最后向上突破。"""

    pattern_id = "rising_flag"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        pole = int(_param(params, "pole_bars", 5))
        flag = int(_param(params, "flag_bars", 5))
        min_pole_pct = float(_param(params, "min_pole_pct", 3.0))
        if len(candles) < pole + flag + 1:
            return None
        window = candles[-(pole + flag + 1) :]
        pole_seg = window[:pole]
        flag_seg = window[pole : pole + flag]
        cur = window[-1]
        pole_start = pole_seg[0].close
        pole_end = pole_seg[-1].close
        if pole_start <= 0:
            return None
        pole_pct = (pole_end - pole_start) / pole_start * 100
        if pole_pct < min_pole_pct:
            return None
        xs = list(range(len(flag_seg)))
        high_slope = _linreg_slope(xs, [c.high for c in flag_seg])
        low_slope = _linreg_slope(xs, [c.low for c in flag_seg])
        if high_slope is None or low_slope is None:
            return None
        # 旗面偏下行或近似平行
        if high_slope > 0 and low_slope > 0:
            return None
        flag_high = max(c.high for c in flag_seg)
        if cur.close <= flag_high:
            return None
        return PatternResult(self.pattern_id, 0, "bull")


class FallingFlag:
    """下降旗形：先急跌旗杆，再上行整理，最后向下跌破。"""

    pattern_id = "falling_flag"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        pole = int(_param(params, "pole_bars", 5))
        flag = int(_param(params, "flag_bars", 5))
        min_pole_pct = float(_param(params, "min_pole_pct", 3.0))
        if len(candles) < pole + flag + 1:
            return None
        window = candles[-(pole + flag + 1) :]
        pole_seg = window[:pole]
        flag_seg = window[pole : pole + flag]
        cur = window[-1]
        pole_start = pole_seg[0].close
        pole_end = pole_seg[-1].close
        if pole_start <= 0:
            return None
        pole_pct = (pole_end - pole_start) / pole_start * 100
        if pole_pct > -min_pole_pct:
            return None
        xs = list(range(len(flag_seg)))
        high_slope = _linreg_slope(xs, [c.high for c in flag_seg])
        low_slope = _linreg_slope(xs, [c.low for c in flag_seg])
        if high_slope is None or low_slope is None:
            return None
        if high_slope < 0 and low_slope < 0:
            return None
        flag_low = min(c.low for c in flag_seg)
        if cur.close >= flag_low:
            return None
        return PatternResult(self.pattern_id, 0, "bear")


class RisingWedge:
    """上升楔形：高低点同步抬升且收敛，向下跌破下轨 → 看跌。"""

    pattern_id = "rising_wedge"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 20))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        xs = list(range(len(window)))
        hs = [c.high for c in window]
        ls = [c.low for c in window]
        hslope = _linreg_slope(xs, hs)
        lslope = _linreg_slope(xs, ls)
        if hslope is None or lslope is None:
            return None
        if hslope <= 0 or lslope <= 0:
            return None
        # 收敛：下轨抬升更快或振幅收窄
        start_w = hs[0] - ls[0]
        end_w = hs[-2] - ls[-2]
        if start_w <= 0 or end_w >= start_w * 0.95:
            return None
        # 跌破近期下沿
        support = min(ls[-5:-1]) if lookback >= 6 else min(ls[:-1])
        if window[-1].close < support:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class FallingWedge:
    """下降楔形：高低点同步下移且收敛，向上突破上轨 → 看涨。"""

    pattern_id = "falling_wedge"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 20))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        xs = list(range(len(window)))
        hs = [c.high for c in window]
        ls = [c.low for c in window]
        hslope = _linreg_slope(xs, hs)
        lslope = _linreg_slope(xs, ls)
        if hslope is None or lslope is None:
            return None
        if hslope >= 0 or lslope >= 0:
            return None
        start_w = hs[0] - ls[0]
        end_w = hs[-2] - ls[-2]
        if start_w <= 0 or end_w >= start_w * 0.95:
            return None
        resist = max(hs[-5:-1]) if lookback >= 6 else max(hs[:-1])
        if window[-1].close > resist:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class AscendingTriangle:
    """上升三角：高点近似水平 + 低点抬升，向上突破。"""

    pattern_id = "ascending_triangle"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 24))
        flat_tol = float(_param(params, "flat_tolerance_pct", 1.2))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        peaks = _local_peaks(window)
        troughs = _local_troughs(window)
        if len(peaks) < 2 or len(troughs) < 2:
            return None
        pvals = [p for _, p in peaks[-3:]]
        avg_p = sum(pvals) / len(pvals)
        if avg_p <= 0 or max(pvals) - min(pvals) > avg_p * flat_tol / 100:
            return None
        t_vals = [v for _, v in troughs[-3:]]
        if len(t_vals) >= 2 and t_vals[-1] <= t_vals[0]:
            return None
        xs = list(range(len(t_vals)))
        tslope = _linreg_slope(xs, t_vals)
        if tslope is None or tslope <= 0:
            return None
        if window[-1].close > avg_p:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class DescendingTriangle:
    """下降三角：低点近似水平 + 高点下移，向下跌破。"""

    pattern_id = "descending_triangle"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 24))
        flat_tol = float(_param(params, "flat_tolerance_pct", 1.2))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        peaks = _local_peaks(window)
        troughs = _local_troughs(window)
        if len(peaks) < 2 or len(troughs) < 2:
            return None
        tvals = [t for _, t in troughs[-3:]]
        avg_t = sum(tvals) / len(tvals)
        if avg_t <= 0 or max(tvals) - min(tvals) > avg_t * flat_tol / 100:
            return None
        pvals = [v for _, v in peaks[-3:]]
        if len(pvals) >= 2 and pvals[-1] >= pvals[0]:
            return None
        xs = list(range(len(pvals)))
        pslope = _linreg_slope(xs, pvals)
        if pslope is None or pslope >= 0:
            return None
        support = avg_t
        if window[-1].close < support:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class HeadAndShoulders:
    """头肩顶：左肩-头-右肩，头最高，跌破颈线。"""

    pattern_id = "head_and_shoulders"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 40))
        shoulder_tol = float(_param(params, "shoulder_tolerance_pct", 2.5))
        min_sep = int(_param(params, "min_peak_separation", 3))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        peaks = _local_peaks(window)
        if len(peaks) < 3:
            return None
        (i1, s1), (i2, head), (i3, s2) = peaks[-3:]
        if i2 - i1 < min_sep or i3 - i2 < min_sep:
            return None
        if not (head > s1 and head > s2):
            return None
        avg_s = (s1 + s2) / 2.0
        if avg_s <= 0 or abs(s1 - s2) / avg_s * 100 > shoulder_tol:
            return None
        # 颈线：两肩之间的低点
        neck = min(c.low for c in window[i1 : i3 + 1])
        if window[-1].close < neck:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class InverseHeadAndShoulders:
    """头肩底：左肩-头-右肩，头最低，突破颈线。"""

    pattern_id = "inverse_head_and_shoulders"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 40))
        shoulder_tol = float(_param(params, "shoulder_tolerance_pct", 2.5))
        min_sep = int(_param(params, "min_trough_separation", 3))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        troughs = _local_troughs(window)
        if len(troughs) < 3:
            return None
        (i1, s1), (i2, head), (i3, s2) = troughs[-3:]
        if i2 - i1 < min_sep or i3 - i2 < min_sep:
            return None
        if not (head < s1 and head < s2):
            return None
        avg_s = (s1 + s2) / 2.0
        if avg_s <= 0 or abs(s1 - s2) / avg_s * 100 > shoulder_tol:
            return None
        neck = max(c.high for c in window[i1 : i3 + 1])
        if window[-1].close > neck:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class TripleTop:
    """三重顶：三峰接近，跌破颈线。"""

    pattern_id = "triple_top"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 40))
        tol = float(_param(params, "peak_tolerance_pct", 1.8))
        min_sep = int(_param(params, "min_peak_separation", 3))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        peaks = _local_peaks(window)
        if len(peaks) < 3:
            return None
        trio = peaks[-3:]
        for a, b in zip(trio, trio[1:]):
            if b[0] - a[0] < min_sep:
                return None
        vals = [v for _, v in trio]
        avg = sum(vals) / 3.0
        if avg <= 0 or max(vals) - min(vals) > avg * tol / 100:
            return None
        i1, i3 = trio[0][0], trio[2][0]
        neck = min(c.low for c in window[i1 : i3 + 1])
        if window[-1].close < neck:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


class TripleBottom:
    """三重底：三谷接近，突破颈线。"""

    pattern_id = "triple_bottom"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        lookback = int(_param(params, "lookback_bars", 40))
        tol = float(_param(params, "trough_tolerance_pct", 1.8))
        min_sep = int(_param(params, "min_trough_separation", 3))
        if len(candles) < lookback:
            return None
        window = candles[-lookback:]
        troughs = _local_troughs(window)
        if len(troughs) < 3:
            return None
        trio = troughs[-3:]
        for a, b in zip(trio, trio[1:]):
            if b[0] - a[0] < min_sep:
                return None
        vals = [v for _, v in trio]
        avg = sum(vals) / 3.0
        if avg <= 0 or max(vals) - min(vals) > avg * tol / 100:
            return None
        i1, i3 = trio[0][0], trio[2][0]
        neck = max(c.high for c in window[i1 : i3 + 1])
        if window[-1].close > neck:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


BUILTIN_PATTERNS: dict[str, PatternDetector] = {
    "bullish_engulfing": BullishEngulfing(),
    "bearish_engulfing": BearishEngulfing(),
    "hammer": Hammer(),
    "inverted_hammer": InvertedHammer(),
    "hanging_man": HangingMan(),
    "shooting_star": ShootingStar(),
    "long_upper_shadow": LongUpperShadow(),
    "long_lower_shadow": LongLowerShadow(),
    "dark_cloud_cover": DarkCloudCover(),
    "piercing_line": PiercingLine(),
    "morning_star": MorningStar(),
    "evening_star": EveningStar(),
    "three_white_soldiers": ThreeWhiteSoldiers(),
    "three_black_crows": ThreeBlackCrows(),
    "three_outside_up": ThreeOutsideUp(),
    "three_outside_down": ThreeOutsideDown(),
    "rising_three_methods": RisingThreeMethods(),
    "falling_three_methods": FallingThreeMethods(),
    "breakout_high": BreakoutHigh(),
    "breakdown_low": BreakdownLow(),
    "double_top": DoubleTop(),
    "double_bottom": DoubleBottom(),
    "triple_top": TripleTop(),
    "triple_bottom": TripleBottom(),
    "head_and_shoulders": HeadAndShoulders(),
    "inverse_head_and_shoulders": InverseHeadAndShoulders(),
    "rising_wedge": RisingWedge(),
    "falling_wedge": FallingWedge(),
    "ascending_triangle": AscendingTriangle(),
    "descending_triangle": DescendingTriangle(),
    "rising_flag": RisingFlag(),
    "falling_flag": FallingFlag(),
}


def pattern_magnitude(score: float | int | None) -> float:
    """形态强度：配置一律按绝对值理解（兼容历史负数写法）。"""
    try:
        return abs(float(score or 0))
    except (TypeError, ValueError):
        return 0.0


def pattern_score_delta(direction: str, score: float | int | None, *, mode: str = "buy") -> float:
    """按用途把强度换成带符号贡献。

    - buy（偏多告警）：看涨 +强度，看跌 -强度
    - sell（卖出确认）：看跌 +强度，看涨 -0.5*强度
    - short / weight：调用方直接用 pattern_magnitude
    """
    mag = pattern_magnitude(score)
    if mode == "sell":
        return mag if direction == "bear" else -mag * 0.5
    # buy / long-biased
    return mag if direction == "bull" else -mag


def detect_patterns(
    candles: list[Candle],
    active: list[str],
    scores: dict[str, float],
    params: dict[str, dict[str, Any]] | None = None,
) -> list[PatternResult]:
    pattern_params = params or {}
    results: list[PatternResult] = []
    for pid in active:
        detector = BUILTIN_PATTERNS.get(pid)
        if not detector:
            continue
        hit = detector.detect(candles, pattern_params.get(pid))
        if hit:
            # 命中结果只携带强度（正数）；正负由 direction + 调用场景决定
            hit.score = pattern_magnitude(scores.get(pid, 0))
            results.append(hit)
    return results
