"""K 线形态插件。"""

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


def _upper_shadow_bull(c: Candle) -> float:
    return c.high - c.close


def _lower_shadow_bull(c: Candle) -> float:
    return c.open - c.low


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
        lower_shadow = min(cur.open, cur.close) - cur.low
        body = _body(cur)
        upper_shadow = cur.high - max(cur.open, cur.close)
        if lower_shadow >= body * min_lower and upper_shadow <= body * max_upper:
            return PatternResult(self.pattern_id, 0, "bull")
        return None


class ShootingStar:
    pattern_id = "shooting_star"

    def detect(
        self,
        candles: list[Candle],
        params: dict[str, Any] | None = None,
    ) -> PatternResult | None:
        cur = candles[-1]
        if _range(cur) <= 0:
            return None
        min_upper = float(_param(params, "min_upper_shadow_body_ratio", 2.0))
        max_lower = float(_param(params, "max_lower_shadow_body_ratio", 0.5))
        upper_shadow = cur.high - max(cur.open, cur.close)
        body = _body(cur)
        lower_shadow = min(cur.open, cur.close) - cur.low
        if upper_shadow >= body * min_upper and lower_shadow <= body * max_lower:
            return PatternResult(self.pattern_id, 0, "bear")
        return None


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
        if max_body / min_body > max_body_ratio:
            return None

        for c in last3:
            body = _bull_body(c)
            if _upper_shadow_bull(c) > body * max_shadow:
                return None
            if _lower_shadow_bull(c) > body * max_shadow:
                return None

        if not (last3[0].close < last3[1].close < last3[2].close):
            return None
        if last3[1].open <= last3[0].close or last3[2].open <= last3[1].close:
            return None

        return PatternResult(self.pattern_id, 0, "bull")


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


BUILTIN_PATTERNS: dict[str, PatternDetector] = {
    "bullish_engulfing": BullishEngulfing(),
    "bearish_engulfing": BearishEngulfing(),
    "hammer": Hammer(),
    "shooting_star": ShootingStar(),
    "three_white_soldiers": ThreeWhiteSoldiers(),
    "breakout_high": BreakoutHigh(),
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
