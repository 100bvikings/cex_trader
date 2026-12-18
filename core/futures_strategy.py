"""合约多空技术策略：均线结构 + K 线形态必须同时满足才入场。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from core.futures_signals import FuturesOpenIntent
from core.indicators import (
    detect_dry_up_rise,
    detect_ema_death_cross,
    detect_ema_golden_cross,
    detect_ma25_hold_at_ma99,
    detect_ma25_reject_at_ma99,
    detect_ma_angles_expanding,
    detect_ma_breakdown,
    detect_ma_pullback_hold,
    detect_shrink_decline,
    detect_triple_ma_cross_down,
    detect_triple_ma_cross_up,
    is_downtrend_by_ma,
    is_uptrend_by_ma,
    ma_invalidated,
    ma_line,
    ma_slope_pct,
    nearest_fib_touch,
    rsi,
)
from core.models import Candle
from core.patterns.builtin import detect_patterns
from core.scalp_reversal import evaluate_scalp_intents
from core.trend_context import allow_long, allow_short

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

    def has_kind(self, side: Side, kind: str) -> bool:
        hits = self.long_hits if side == "LONG" else self.short_hits
        return any(h.kind == kind for h in hits)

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


def _pattern_hits(
    candles: list[Candle],
    config: dict[str, Any],
    tech: dict[str, Any],
) -> tuple[list[ConfluenceHit], list[ConfluenceHit]]:
    long_hits: list[ConfluenceHit] = []
    short_hits: list[ConfluenceHit] = []
    pat_cfg = tech.get("patterns", {})
    if not pat_cfg.get("enabled", True):
        return long_hits, short_hits
    scoring_pat = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
    )
    active = list(pat_cfg.get("active") or scoring_pat.get("active") or [])
    scores_map = dict(scoring_pat.get("scores") or {})
    params_map = dict(scoring_pat.get("params") or {})
    for k, v in (pat_cfg.get("params") or {}).items():
        params_map[k] = {**(params_map.get(k) or {}), **v}
    for h in detect_patterns(candles, active, scores_map, params_map):
        # 强度绝对值作权重：看跌形态进空头边，不因配置符号扣分
        mag = abs(float(h.score)) if h.score else 0.0
        weight = max(1.0, mag / 10.0) if mag else 1.0
        hit = ConfluenceHit("pattern", h.pattern_id, weight=weight)
        if h.direction == "bull":
            long_hits.append(hit)
        else:
            short_hits.append(hit)
    return long_hits, short_hits


def evaluate_futures_technical(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    symbol: str = "",
    trend_candles: list[Candle] | None = None,
) -> TechnicalEvaluation:
    """对一组合约 K 线做多空评估。

    核心规则（币安 7/25/99）：
    - 大趋势在 4h：收盘相对 MA99 站位（由 allow_long/short 过滤）
    - 点位在 1h：K 线向上/向下穿过 MA7/25/99 三线
    - 精准确认：必须同时有同向 K 线形态
    """
    out = TechnicalEvaluation()
    tech = _tech_cfg(config)
    if not tech.get("enabled", True):
        return out
    ma_cfg = tech.get("ma", {}) or {}
    ma_period = int(ma_cfg.get("key_period", 25))
    slow_period = int(ma_cfg.get("slow_key_period", 99))
    triple_periods = [int(x) for x in (ma_cfg.get("triple_periods") or [7, 25, 99])]
    # 入场需覆盖 MA99 回踩/上抽；三均线开口在数据不足时自动跳过
    need = max(ma_period + 10, slow_period + 12, 40)
    if len(candles) < need:
        return out

    closes = np.array([c.close for c in candles], dtype=float)
    trend_cs = trend_candles if trend_candles and len(trend_candles) >= need else candles
    trend_closes = np.array([c.close for c in trend_cs], dtype=float)

    ind_cfg = config.get("indicators", {})
    rsi_period = int(ind_cfg.get("rsi_period", 14))
    rsi_vals = rsi(closes, rsi_period)
    cur_rsi = float(rsi_vals[-1]) if len(rsi_vals) and not np.isnan(rsi_vals[-1]) else None
    out.rsi = cur_rsi

    kind = str(ma_cfg.get("kind", "sma"))
    triple = triple_periods
    touch_tol = float(ma_cfg.get("pullback_touch_tol_pct", 1.2))
    break_tol = float(ma_cfg.get("pullback_break_tol_pct", 0.15))

    # ---- K 线形态（必须）----
    pat_long, pat_short = _pattern_hits(candles, config, tech)
    out.long_hits.extend(pat_long)
    out.short_hits.extend(pat_short)

    # ---- 均线主结构（必须）----
    if ma_cfg.get("enabled", True):
        slope_lb = int(ma_cfg.get("slope_lookback", 5))
        min_up = float(ma_cfg.get("min_up_slope_pct", 0.0))
        max_dn = float(ma_cfg.get("max_down_slope_pct", 0.0))
        # 趋势用上一根收盘判断，避免回撤当根短暂贴近/刺穿均线导致趋势判定失败
        prior_closes = closes[:-1] if len(closes) > ma_period + slope_lb + 2 else closes
        prior_trend = (
            trend_closes[:-1]
            if len(trend_closes) > ma_period + slope_lb + 2
            else trend_closes
        )
        uptrend = is_uptrend_by_ma(
            prior_trend,
            period=ma_period,
            kind=kind,
            slope_lookback=slope_lb,
            min_slope_pct=min_up,
            align_periods=triple if ma_cfg.get("require_triple_align_trend", False) else None,
        ) or is_uptrend_by_ma(
            prior_closes,
            period=ma_period,
            kind=kind,
            slope_lookback=slope_lb,
            min_slope_pct=min_up,
        )
        downtrend = is_downtrend_by_ma(
            prior_trend,
            period=ma_period,
            kind=kind,
            slope_lookback=slope_lb,
            max_slope_pct=max_dn,
            align_periods=triple,
        ) or is_downtrend_by_ma(
            prior_closes,
            period=ma_period,
            kind=kind,
            slope_lookback=slope_lb,
            max_slope_pct=max_dn,
            align_periods=triple,
        )

        # 主结构：1h K 线穿过 MA7/25/99（大趋势由 4h MA99 在 intents 里过滤）
        min_brk = float(ma_cfg.get("triple_cross_min_break_pct", 0.15))
        max_stack = float(ma_cfg.get("triple_cross_max_stack_pct", 2.5))
        if ma_cfg.get("triple_cross_long", True):
            cross_up = detect_triple_ma_cross_up(
                candles,
                periods=triple,
                kind=kind,
                min_break_pct=min_brk,
                max_stack_pct=max_stack,
            )
            if cross_up:
                out.long_hits.append(
                    ConfluenceHit(
                        "ma",
                        (
                            f"穿三均线向上{cross_up['periods']}"
                            f"(破幅{cross_up['break_pct']:+.2f}%)"
                        ),
                        weight=2.8,
                    )
                )
        if ma_cfg.get("triple_cross_short", True):
            cross_dn = detect_triple_ma_cross_down(
                candles,
                periods=triple,
                kind=kind,
                min_break_pct=min_brk,
                max_stack_pct=max_stack,
            )
            if cross_dn:
                out.short_hits.append(
                    ConfluenceHit(
                        "ma",
                        (
                            f"穿三均线向下{cross_dn['periods']}"
                            f"(破幅{cross_dn['break_pct']:+.2f}%)"
                        ),
                        weight=2.8,
                    )
                )

        # 辅结构：回撤 MA25 / 跌破开口（与穿三均线并存，_side_ready 任一即可）
        # 做多：上升趋势 + 回撤 MA25 未跌破
        if ma_cfg.get("pullback_long", True) and uptrend:
            pb = detect_ma_pullback_hold(
                candles,
                period=ma_period,
                kind=kind,
                touch_tol_pct=touch_tol,
                break_tol_pct=break_tol,
            )
            if pb:
                out.long_hits.append(
                    ConfluenceHit(
                        "ma",
                        f"上升回撤MA{ma_period}支撑@{pb['ma']:.6g}({pb['distance_pct']:+.2f}%)",
                        weight=2.0,
                    )
                )

        # 做多：大趋势仍上（MA99 向上）时，MA25 回踩 MA99 未有效跌破
        # 注：回踩阶段 MA25 斜率常已转平/向下；默认仍要求 MA99 明确向上（勿用近零斜率凑数）
        if ma_cfg.get("ma25_hold_ma99_long", True):
            slow_line = ma_line(closes, slow_period, kind=kind)
            slow_slope = ma_slope_pct(slow_line, slope_lb)
            ma99_up = slow_slope is not None and slow_slope >= float(
                ma_cfg.get("ma99_min_up_slope_pct", 0.0)
            )
            # 默认：MA99 上行，或 1h 上升趋势；可关 require_uptrend_or_ma99
            allow_hold = ma99_up or (
                uptrend and bool(ma_cfg.get("ma25_hold_allow_1h_uptrend", True))
            )
            if allow_hold:
                hold = detect_ma25_hold_at_ma99(
                    candles,
                    fast_period=ma_period,
                    slow_period=slow_period,
                    kind=kind,
                    approach_tol_pct=float(ma_cfg.get("ma25_ma99_approach_tol_pct", 1.5)),
                    break_tol_pct=float(ma_cfg.get("ma25_ma99_break_tol_pct", 0.25)),
                    approach_lookback=int(ma_cfg.get("ma25_ma99_approach_lookback", 8)),
                )
                if hold:
                    out.long_hits.append(
                        ConfluenceHit(
                            "ma",
                            (
                                f"MA{ma_period}回踩MA{slow_period}未跌破"
                                f"(间距{hold['gap_pct']:+.2f}%)"
                            ),
                            weight=2.2,
                        )
                    )

        # 做空：下跌趋势中跌破 MA25 + 三均线开口扩大
        if ma_cfg.get("breakdown_short", True):
            br = detect_ma_breakdown(candles, period=ma_period, kind=kind)
            expand = detect_ma_angles_expanding(
                closes,
                periods=triple,
                kind=kind,
                lookback=int(ma_cfg.get("expand_lookback", 3)),
                min_expand_pct=float(ma_cfg.get("min_expand_pct", 0.05)),
            )
            require_down = bool(ma_cfg.get("require_downtrend_for_short", True))
            if br and expand and (downtrend or not require_down):
                detail = (
                    f"跌破MA{ma_period}@{br['ma']:.6g} + "
                    f"三线开口扩大({expand['periods']})"
                )
                weight = 2.5 if downtrend else 2.0
                out.short_hits.append(ConfluenceHit("ma", detail, weight=weight))

        # 做空：大趋势仍下（MA99 向下）时，MA25 上抽接近 MA99 未有效突破
        if ma_cfg.get("ma25_reject_ma99_short", True):
            slow_line = ma_line(closes, slow_period, kind=kind)
            slow_slope = ma_slope_pct(slow_line, slope_lb)
            ma99_dn = slow_slope is not None and slow_slope <= float(
                ma_cfg.get("ma99_max_down_slope_pct", 0.0)
            )
            allow_rej = ma99_dn or (
                downtrend and bool(ma_cfg.get("ma25_reject_allow_1h_downtrend", True))
            )
            if allow_rej:
                rej = detect_ma25_reject_at_ma99(
                    candles,
                    fast_period=ma_period,
                    slow_period=slow_period,
                    kind=kind,
                    approach_tol_pct=float(ma_cfg.get("ma25_ma99_approach_tol_pct", 1.5)),
                    break_tol_pct=float(ma_cfg.get("ma25_ma99_break_tol_pct", 0.25)),
                    approach_lookback=int(ma_cfg.get("ma25_ma99_approach_lookback", 8)),
                )
                if rej:
                    out.short_hits.append(
                        ConfluenceHit(
                            "ma",
                            (
                                f"MA{ma_period}上抽MA{slow_period}未突破"
                                f"(间距{rej['gap_pct']:+.2f}%)"
                            ),
                            weight=2.2,
                        )
                    )

        # 辅助：金叉/死叉（ alone 不足以开仓，需与形态共振）
        if ma_cfg.get("golden_cross_long", True):
            fast = int(ma_cfg.get("fast_period", 20))
            slow = int(ma_cfg.get("slow_period", 50))
            if detect_ema_golden_cross(closes, fast_period=fast, slow_period=slow):
                out.long_hits.append(ConfluenceHit("ma", f"EMA{fast}/{slow}金叉", weight=1.2))
        if ma_cfg.get("death_cross_short", True):
            fast = int(ma_cfg.get("fast_period", 20))
            slow = int(ma_cfg.get("slow_period", 50))
            if detect_ema_death_cross(closes, fast_period=fast, slow_period=slow):
                out.short_hits.append(ConfluenceHit("ma", f"EMA{fast}/{slow}死叉", weight=1.2))

    # ---- 辅助过滤：斐波那契 / RSI / 量能（加分，不单独开仓）----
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
                        weight=0.8,
                    )
                )
            else:
                out.short_hits.append(
                    ConfluenceHit(
                        "fibonacci",
                        f"Fib{lvl}阻力@{touch['level_price']:.6g}",
                        weight=0.8,
                    )
                )

    rsi_cfg = tech.get("rsi", {})
    if rsi_cfg.get("enabled", True) and cur_rsi is not None:
        oversold = float(rsi_cfg.get("oversold", 30))
        overbought = float(rsi_cfg.get("overbought", 70))
        if cur_rsi <= oversold:
            out.long_hits.append(ConfluenceHit("rsi", f"RSI超卖{cur_rsi:.1f}", weight=0.6))
        elif cur_rsi >= overbought:
            out.short_hits.append(ConfluenceHit("rsi", f"RSI超买{cur_rsi:.1f}", weight=0.6))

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
            out.long_hits.append(ConfluenceHit("volume", "缩量下跌见底", weight=0.8))
        if vol_cfg.get("dry_up_rise_short", True) and detect_dry_up_rise(
            candles,
            lookback=lookback,
            vol_ma_period=vma,
            max_vol_ratio=ratio,
            min_price_change_pct=min_chg,
        ):
            out.short_hits.append(ConfluenceHit("volume", "无量上涨见顶", weight=0.8))

    out.long_score = sum(h.weight for h in out.long_hits)
    out.short_score = sum(h.weight for h in out.short_hits)
    return out


def _ma_invalidation_cfg(config: dict[str, Any]) -> dict[str, Any]:
    risk = (
        (config.get("trading") or {})
        .get("futures_paper", {})
        .get("risk", {})
        or {}
    )
    return risk.get("ma_invalidation") or {}


def entry_blocked_by_ma_invalidation(
    candles: list[Candle],
    *,
    side: Side,
    config: dict[str, Any],
) -> bool:
    """开仓前用与出场相同的均线失效规则预检，避免开完立刻被 FUT_MA_INVALIDATION 砍掉。"""
    ma_inv = _ma_invalidation_cfg(config)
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


def _side_ready(ev: TechnicalEvaluation, side: Side, tech: dict[str, Any]) -> bool:
    """入场硬门槛：默认必须同时具备均线结构 + K 线形态。"""
    hits = ev.long_hits if side == "LONG" else ev.short_hits
    score = ev.long_score if side == "LONG" else ev.short_score
    if side == "SHORT":
        min_hits = float(tech.get("min_confluence_short", tech.get("min_confluence", 2)))
        min_count = int(tech.get("min_signal_count_short", tech.get("min_signal_count", 2)))
    else:
        min_hits = float(tech.get("min_confluence", 2))
        min_count = int(tech.get("min_signal_count", 2))
    if score < min_hits or len(hits) < min_count:
        return False
    require_both = bool(tech.get("require_ma_and_pattern", True))
    if require_both:
        if not ev.has_kind(side, "ma") or not ev.has_kind(side, "pattern"):
            return False
        # 做多：主认穿三均线向上；兼容旧回撤/回踩
        if side == "LONG":
            ma_ok = any(
                ("穿三均线向上" in h.detail)
                or ("回撤MA" in h.detail)
                or ("回踩MA" in h.detail)
                for h in hits
                if h.kind == "ma"
            )
            if not ma_ok:
                return False
        # 做空：主认穿三均线向下；兼容旧跌破/上抽
        if side == "SHORT":
            ma_ok = any(
                ("穿三均线向下" in h.detail)
                or ("跌破MA" in h.detail)
                or ("上抽MA" in h.detail)
                for h in hits
                if h.kind == "ma"
            )
            if not ma_ok:
                return False
    return True


def intents_from_technical(
    candles: list[Candle],
    config: dict[str, Any],
    *,
    symbol: str,
    price: float | None = None,
    trend_candles: list[Candle] | None = None,
) -> list[FuturesOpenIntent]:
    """1h 穿三均线入场 + 4h MA99 趋势过滤；另可附带急跌/急拉快进快出 scalp。

    结构单：穿三均线 + K 线形态必须同时满足；4h 收盘须在 MA99 正确一侧。
    """
    tech = _tech_cfg(config)
    if not tech.get("enabled", True):
        return []
    ev = evaluate_futures_technical(
        candles, config, symbol=symbol, trend_candles=trend_candles
    )
    px = float(price if price is not None else candles[-1].close)

    def _pack(side: Side, hits: list[ConfluenceHit], score: float) -> FuturesOpenIntent:
        reasons = [f"{h.kind}:{h.detail}" for h in hits]
        mapped = min(95.0, 50.0 + float(score) * 8.0)
        return FuturesOpenIntent(
            symbol=symbol,
            side=side,
            reason=f"技术共振{score:.1f} ({'; '.join(reasons)})",
            alert_type="FUT_TECH_LONG" if side == "LONG" else "FUT_TECH_SHORT",
            price=px,
            score=mapped,
            style="structure",
        )

    long_ok = _side_ready(ev, "LONG", tech)
    short_ok = _side_ready(ev, "SHORT", tech)
    if long_ok:
        ok, _ = allow_long(
            entry_candles=candles,
            trend_candles=trend_candles,
            config=config,
            style="structure",
        )
        if not ok:
            long_ok = False
        elif entry_blocked_by_ma_invalidation(candles, side="LONG", config=config):
            long_ok = False
    if short_ok:
        ok, _ = allow_short(
            entry_candles=candles,
            trend_candles=trend_candles,
            config=config,
            style="structure",
        )
        if not ok:
            short_ok = False
        elif entry_blocked_by_ma_invalidation(candles, side="SHORT", config=config):
            short_ok = False

    structure: list[FuturesOpenIntent] = []
    if long_ok and short_ok:
        if ev.long_score > ev.short_score:
            structure = [_pack("LONG", ev.long_hits, ev.long_score)]
        elif ev.short_score > ev.long_score:
            structure = [_pack("SHORT", ev.short_hits, ev.short_score)]
    elif long_ok:
        structure = [_pack("LONG", ev.long_hits, ev.long_score)]
    elif short_ok:
        structure = [_pack("SHORT", ev.short_hits, ev.short_score)]

    # 急跌锤子反弹 / 急拉见顶回撤 — 快进快出（可与结构单并存时取更高分）
    scalps = evaluate_scalp_intents(candles, config, trend_candles=trend_candles)
    scalp_intents = [
        FuturesOpenIntent(
            symbol=symbol,
            side=s.side,
            reason=s.reason,
            alert_type=s.alert_type,
            price=px,
            score=s.score,
            max_hold_hours=s.max_hold_hours,
            size_mult=s.size_mult,
            style="scalp",
        )
        for s in scalps
        if not entry_blocked_by_ma_invalidation(candles, side=s.side, config=config)
    ]

    if structure and scalp_intents:
        best_s = structure[0]
        best_sc = scalp_intents[0]
        # 风险厌恶：结构与 scalp 方向冲突时放弃
        if best_s.side != best_sc.side:
            return structure
        return [best_s if best_s.score >= best_sc.score else best_sc]
    return structure or scalp_intents
