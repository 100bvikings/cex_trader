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
        lows = [c.low for c in window]
        troughs: list[tuple[int, float]] = []
        for i in range(2, len(window) - 2):
            if lows[i] <= lows[i - 1] and lows[i] <= lows[i - 2] and lows[i] <= lows[i + 1] and lows[i] <= lows[i + 2]:
                troughs.append((i, lows[i]))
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
    "breakout_high": BreakoutHigh(),
    "breakdown_low": BreakdownLow(),
    "double_top": DoubleTop(),
    "double_bottom": DoubleBottom(),
}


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
            hit.score = scores.get(pid, 0)
            results.append(hit)
    return results
