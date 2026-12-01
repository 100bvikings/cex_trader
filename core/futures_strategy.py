"""合约多空技术策略：形态 + 均线 + 斐波那契 + RSI + 量能 共振开仓。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from core.futures_signals import FuturesOpenIntent
from core.indicators import (
    detect_dry_up_rise,
    detect_ema_death_cross,
    detect_ema_golden_cross,
    detect_shrink_decline,
    nearest_fib_touch,
    rsi,
)
from core.models import Candle
from core.patterns.builtin import detect_patterns

Side = Literal["LONG", "SHORT"]


@dataclass
class ConfluenceHit:
    kind: str
    detail: str
    weight: float = 1.0


@dataclass
class TechnicalEvaluation:
    long_hits: list[ConfluenceHit] = field(default_factory=list)
    short_hits: list[ConfluenceHit] = field(default_factory=list)
    long_score: float = 0.0
    short_score: float = 0.0
    rsi: float | None = None

    @property
    def preferred_side(self) -> Side | None:
        if self.long_score <= 0 and self.short_score <= 0:
            return None
        if self.long_score > self.short_score:
            return "LONG"
        if self.short_score > self.long_score:
            return "SHORT"
        return None


def _tech_cfg(config: dict[str, Any]) -> dict[str, Any]:
    fut = config.get("trading", {}).get("futures_paper", {})
    return fut.get("technical", {}) or {}


def evaluate_futures_technical(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    symbol: str = "",
) -> TechnicalEvaluation:
    """对一组合约 K 线做多空共振评估（无方向偏好）。"""
    out = TechnicalEvaluation()
    tech = _tech_cfg(config)
    if not tech.get("enabled", True):
        return out
    if len(candles) < 30:
        return out

    closes = np.array([c.close for c in candles], dtype=float)
    ind_cfg = config.get("indicators", {})
    rsi_period = int(ind_cfg.get("rsi_period", 14))
    rsi_vals = rsi(closes, rsi_period)
    cur_rsi = float(rsi_vals[-1]) if len(rsi_vals) and not np.isnan(rsi_vals[-1]) else None
    out.rsi = cur_rsi

    # ---- K 线形态 ----
    pat_cfg = tech.get("patterns", {})
    if pat_cfg.get("enabled", True):
        scoring_pat = (
            config.get("scoring", {})
            .get("dimensions", {})
            .get("technical", {})
            .get("patterns", {})
        )
        active = list(pat_cfg.get("active") or scoring_pat.get("active") or [])
        scores_map = dict(scoring_pat.get("scores") or {})
        params_map = dict(scoring_pat.get("params") or {})
        # 允许 technical.patterns.params 覆盖
        for k, v in (pat_cfg.get("params") or {}).items():
            params_map[k] = {**(params_map.get(k) or {}), **v}
        hits = detect_patterns(candles, active, scores_map, params_map)
        for h in hits:
            # 单一明确形态至少计 1.0，便于与 min_confluence 对齐
            weight = max(1.0, abs(float(h.score)) / 10.0) if h.score else 1.0
            hit = ConfluenceHit("pattern", h.pattern_id, weight=weight)
            if h.direction == "bull":
                out.long_hits.append(hit)
            else:
                out.short_hits.append(hit)

    # ---- 均线金叉/死叉 ----
    ma_cfg = tech.get("ma", {})
    if ma_cfg.get("enabled", True):
        fast = int(ma_cfg.get("fast_period", (ind_cfg.get("ema") or [20, 50])[0]))
        slow = int(ma_cfg.get("slow_period", (ind_cfg.get("ema") or [20, 50])[-1]))
        if ma_cfg.get("golden_cross_long", True) and detect_ema_golden_cross(
            closes, fast_period=fast, slow_period=slow
        ):
            out.long_hits.append(ConfluenceHit("ma", f"EMA{fast}/{slow}金叉", weight=1.5))
        if ma_cfg.get("death_cross_short", True) and detect_ema_death_cross(
            closes, fast_period=fast, slow_period=slow
        ):
            out.short_hits.append(ConfluenceHit("ma", f"EMA{fast}/{slow}死叉", weight=1.5))

    # ---- 斐波那契支撑/阻力 ----
    fib_cfg = tech.get("fibonacci", {})
    if fib_cfg.get("enabled", True):
        touch = nearest_fib_touch(
            candles,
            lookback_bars=int(fib_cfg.get("lookback_bars", 48)),
            levels=list(fib_cfg.get("levels") or [0.382, 0.5, 0.618]),
            tolerance_pct=float(fib_cfg.get("tolerance_pct", 0.4)),
        )
        if touch:
            lvl = touch["level"]
            if touch["kind"] == "support":
                out.long_hits.append(
                    ConfluenceHit(
                        "fibonacci",
                        f"Fib{lvl}支撑@{touch['level_price']:.6g}",
                        weight=1.2,
                    )
                )
            else:
                out.short_hits.append(
                    ConfluenceHit(
                        "fibonacci",
                        f"Fib{lvl}阻力@{touch['level_price']:.6g}",
                        weight=1.2,
                    )
                )

    # ---- RSI ----
    rsi_cfg = tech.get("rsi", {})
    if rsi_cfg.get("enabled", True) and cur_rsi is not None:
        oversold = float(rsi_cfg.get("oversold", 30))
        overbought = float(rsi_cfg.get("overbought", 70))
        if cur_rsi <= oversold:
            out.long_hits.append(ConfluenceHit("rsi", f"RSI超卖{cur_rsi:.1f}", weight=1.0))
        elif cur_rsi >= overbought:
            out.short_hits.append(ConfluenceHit("rsi", f"RSI超买{cur_rsi:.1f}", weight=1.0))

    # ---- 量能背离 ----
    vol_cfg = tech.get("volume", {})
    if vol_cfg.get("enabled", True):
        lookback = int(vol_cfg.get("lookback", 5))
        vma = int(vol_cfg.get("vol_ma_period", 20))
        ratio = float(vol_cfg.get("max_vol_ratio", 0.7))
        min_chg = float(vol_cfg.get("min_price_change_pct", 1.5))
        if vol_cfg.get("shrink_decline_long", True) and detect_shrink_decline(
            candles,
            lookback=lookback,
            vol_ma_period=vma,
            max_vol_ratio=ratio,
            min_price_change_pct=min_chg,
        ):
            out.long_hits.append(ConfluenceHit("volume", "缩量下跌见底", weight=1.2))
        if vol_cfg.get("dry_up_rise_short", True) and detect_dry_up_rise(
            candles,
            lookback=lookback,
            vol_ma_period=vma,
            max_vol_ratio=ratio,
            min_price_change_pct=min_chg,
        ):
            out.short_hits.append(ConfluenceHit("volume", "无量上涨见顶", weight=1.2))

    out.long_score = sum(h.weight for h in out.long_hits)
    out.short_score = sum(h.weight for h in out.short_hits)
    return out


def intents_from_technical(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    symbol: str,
    price: float | None = None,
) -> list[FuturesOpenIntent]:
    """达到最小共振数时生成开仓意图；多空同时达标时取分高一侧，平局则两侧都不出。"""
    tech = _tech_cfg(config)
    if not tech.get("enabled", True):
        return []
    min_hits = float(tech.get("min_confluence", 2))
    ev = evaluate_futures_technical(candles, config, symbol=symbol)
    px = float(price if price is not None else candles[-1].close)

    def _pack(side: Side, hits: list[ConfluenceHit], score: float) -> FuturesOpenIntent:
        reasons = [f"{h.kind}:{h.detail}" for h in hits]
        return FuturesOpenIntent(
            symbol=symbol,
            side=side,
            reason=f"技术共振{score:.1f} ({'; '.join(reasons)})",
            alert_type="FUT_TECH_LONG" if side == "LONG" else "FUT_TECH_SHORT",
            price=px,
        )

    long_ok = ev.long_score >= min_hits and len(ev.long_hits) >= 1
    short_ok = ev.short_score >= min_hits and len(ev.short_hits) >= 1
    # 也允许用 hit 数量门槛
    min_count = int(tech.get("min_signal_count", 2))
    long_ok = long_ok and len(ev.long_hits) >= min_count
    short_ok = short_ok and len(ev.short_hits) >= min_count

    if long_ok and short_ok:
        if ev.long_score > ev.short_score:
            return [_pack("LONG", ev.long_hits, ev.long_score)]
        if ev.short_score > ev.long_score:
            return [_pack("SHORT", ev.short_hits, ev.short_score)]
        return []  # 平局：不偏好，观望
    if long_ok:
        return [_pack("LONG", ev.long_hits, ev.long_score)]
    if short_ok:
        return [_pack("SHORT", ev.short_hits, ev.short_score)]
    return []
