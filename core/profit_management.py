"""盈利管理：亏小钱赚大钱 — 分批止盈、短时脉冲止盈、底仓保留、板块加权。

现货偏长线：较宽止损、分批止盈后保留底仓，趋势+均线+形态仍有利时不急于清仓。
合约偏短线：开仓即带紧止损，脉冲行情快进快出扩大优势。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from core.indicators import is_uptrend_by_ma, is_downtrend_by_ma, rsi
from core.models import Candle
from core.patterns.builtin import detect_patterns

Side = Literal["LONG", "SHORT", "spot"]


@dataclass
class ProfitAction:
    alert_type: str
    reason: str
    close_pct: float  # 1–100
    hard_rule: bool = True
    level_key: str | None = None  # e.g. ladder:0 / spike


@dataclass
class SectorBias:
    hot_sectors: list[str] = field(default_factory=list)
    bonus: float = 0.0
    size_mult: float = 1.0


def _pm_cfg(config: dict[str, Any]) -> dict[str, Any]:
    return (config.get("trading") or {}).get("profit_management") or {}


def market_style_cfg(config: dict[str, Any], market: str) -> dict[str, Any]:
    pm = _pm_cfg(config)
    key = "futures" if market in ("usdt_m", "futures") else "spot"
    return pm.get(key) or {}


def effective_stop_loss_pct(config: dict[str, Any], market: str, fallback: float) -> float:
    style = market_style_cfg(config, market)
    if style.get("stop_loss_pct") is not None:
        return float(style["stop_loss_pct"])
    return float(fallback)


def _taken_keys(taken: set[str] | None) -> set[str]:
    return set(taken or ())


def _trend_favorable(
    candles: list[Candle],
    *,
    side: Side,
    config: dict[str, Any],
) -> bool:
    if len(candles) < 40:
        return False
    closes = np.array([c.close for c in candles], dtype=float)
    style = market_style_cfg(config, "spot" if side == "spot" else "futures")
    ma_period = int(style.get("core_ma_period", 25))
    kind = str(style.get("core_ma_kind", "sma"))
    if side in ("LONG", "spot"):
        return is_uptrend_by_ma(closes, period=ma_period, kind=kind)
    return is_downtrend_by_ma(closes, period=ma_period, kind=kind, align_periods=[7, ma_period, 99])


def _bullish_pattern(candles: list[Candle], config: dict[str, Any]) -> bool:
    pat = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
    )
    active = [p for p in (pat.get("active") or []) if p]
    bullish = {
        "hammer",
        "inverted_hammer",
        "bullish_engulfing",
        "piercing_line",
        "morning_star",
        "long_lower_shadow",
        "three_white_soldiers",
        "double_bottom",
        "breakout_high",
    }
    use = [p for p in active if p in bullish] or list(bullish)
    hits = detect_patterns(candles, use, pat.get("scores") or {}, pat.get("params") or {})
    return any(h.direction == "bull" for h in hits)


def _bearish_pattern(candles: list[Candle], config: dict[str, Any]) -> bool:
    pat = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
    )
    active = [p for p in (pat.get("active") or []) if p]
    bearish = {
        "shooting_star",
        "hanging_man",
        "bearish_engulfing",
        "dark_cloud_cover",
        "evening_star",
        "long_upper_shadow",
        "three_black_crows",
        "double_top",
        "breakdown_low",
    }
    use = [p for p in active if p in bearish] or list(bearish)
    hits = detect_patterns(candles, use, pat.get("scores") or {}, pat.get("params") or {})
    return any(h.direction == "bear" for h in hits)


def evaluate_ladder_take_profit(
    *,
    pnl_pct: float,
    style_cfg: dict[str, Any],
    taken: set[str] | None = None,
) -> ProfitAction | None:
    ladder = style_cfg.get("take_profit_ladder") or {}
    if not ladder.get("enabled", True):
        return None
    levels = list(ladder.get("levels") or [])
    taken_keys = _taken_keys(taken)
    # 由低到高找第一个未触发且 pnl 达标的档
    ranked = sorted(
        enumerate(levels),
        key=lambda iv: float(iv[1].get("pnl_pct", 0)),
    )
    for idx, lvl in ranked:
        key = f"ladder:{idx}"
        if key in taken_keys:
            continue
        need = float(lvl.get("pnl_pct", 0))
        close_pct = float(lvl.get("close_pct", 30))
        if pnl_pct >= need and close_pct > 0:
            return ProfitAction(
                alert_type="PARTIAL_TAKE_PROFIT",
                reason=f"分批止盈 浮盈{pnl_pct:+.1f}%≥{need:g}% 平{close_pct:g}%",
                close_pct=min(100.0, close_pct),
                level_key=key,
            )
    return None


def evaluate_spike_scalp(
    candles: list[Candle],
    *,
    side: Side,
    pnl_pct: float,
    config: dict[str, Any],
    taken: set[str] | None = None,
) -> ProfitAction | None:
    """短时拉升/暴跌脉冲：盈利时快进快出一部分，底仓可留。"""
    if "spike" in _taken_keys(taken):
        return None
    style = market_style_cfg(config, "spot" if side == "spot" else "futures")
    scalp = style.get("spike_scalp") or {}
    if not scalp.get("enabled", True):
        return None
    min_pnl = float(scalp.get("min_pnl_pct", 3))
    if pnl_pct < min_pnl:
        return None
    if len(candles) < 6:
        return None
    lookback = int(scalp.get("lookback_bars", 3))
    start = candles[-(lookback + 1)].close
    end = candles[-1].close
    if start <= 0:
        return None
    move = (end - start) / start * 100
    close_pct = float(scalp.get("close_pct", 30))

    if side in ("LONG", "spot"):
        need = float(scalp.get("long_spike_pct", scalp.get("spike_pct", 6)))
        if move >= need:
            return ProfitAction(
                alert_type="SPIKE_SCALP",
                reason=f"短时拉升{move:+.1f}%≥{need:g}% 快盈平{close_pct:g}%",
                close_pct=min(100.0, close_pct),
                level_key="spike",
            )
    elif side == "SHORT":
        need = float(scalp.get("short_dump_pct", 6))
        if move > -need:
            return None
        # 进入超卖更确认脉冲止盈
        closes = np.array([c.close for c in candles], dtype=float)
        rsi_period = int(config.get("indicators", {}).get("rsi_period", 14))
        r = rsi(closes, rsi_period)
        cur = float(r[-1]) if len(r) and not np.isnan(r[-1]) else 50.0
        oversold = float(scalp.get("rsi_oversold", 30))
        if cur > oversold and not scalp.get("allow_without_rsi", False):
            return None
        return ProfitAction(
            alert_type="SPIKE_SCALP",
            reason=f"短时暴跌{move:+.1f}%≤{-need:g}% RSI{cur:.0f} 快盈平{close_pct:g}%",
            close_pct=min(100.0, close_pct),
            level_key="spike",
        )
    return None


def evaluate_core_trend_exit(
    candles: list[Candle],
    *,
    side: Side,
    pnl_pct: float,
    config: dict[str, Any],
) -> ProfitAction | None:
    """底仓退出：趋势/均线/形态不再有利时清仓剩余。"""
    style = market_style_cfg(config, "spot" if side == "spot" else "futures")
    if not style.get("core_exit_require_ma_and_pattern", True):
        return None
    # 仅在已有浮盈或接近成本时用形态清底仓；深亏走硬止损
    if pnl_pct < float(style.get("core_exit_min_pnl_pct", -1)):
        return None
    fav = _trend_favorable(candles, side=side, config=config)
    if side in ("LONG", "spot"):
        pattern_ok = _bullish_pattern(candles, config)
        if fav and pattern_ok:
            return None
        if not fav and _bearish_pattern(candles, config):
            return ProfitAction(
                alert_type="CORE_TREND_EXIT",
                reason="底仓：上升结构失效+看跌形态，清仓",
                close_pct=100.0,
            )
    else:
        pattern_ok = _bearish_pattern(candles, config)
        if fav and pattern_ok:
            return None
        if not fav and _bullish_pattern(candles, config):
            return ProfitAction(
                alert_type="CORE_TREND_EXIT",
                reason="底仓：下跌结构失效+看涨形态，清仓",
                close_pct=100.0,
            )
    return None


def evaluate_profit_actions(
    candles: list[Candle],
    *,
    side: Side,
    pnl_pct: float,
    config: dict[str, Any],
    taken: set[str] | None = None,
) -> list[ProfitAction]:
    """按优先级返回可执行动作（调用方取第一个）。"""
    style = market_style_cfg(config, "spot" if side == "spot" else "futures")
    actions: list[ProfitAction] = []
    spike = evaluate_spike_scalp(
        candles, side=side, pnl_pct=pnl_pct, config=config, taken=taken
    )
    if spike:
        actions.append(spike)
    ladder = evaluate_ladder_take_profit(pnl_pct=pnl_pct, style_cfg=style, taken=taken)
    if ladder:
        actions.append(ladder)
    core = evaluate_core_trend_exit(
        candles, side=side, pnl_pct=pnl_pct, config=config
    )
    if core:
        actions.append(core)
    return actions


def sector_of_symbol(symbol: str) -> str:
    from core.market_sectors import is_ai_symbol, is_meme_symbol

    if is_meme_symbol(symbol):
        return "meme"
    if is_ai_symbol(symbol):
        return "ai"
    return "other"


def compute_sector_bias(
    market_rows: list[dict[str, Any]],
    config: dict[str, Any],
) -> SectorBias:
    """按 24h 涨幅聚合板块，热点板块加权。"""
    rot = _pm_cfg(config).get("sector_rotation") or {}
    if not rot.get("enabled", True):
        return SectorBias()
    buckets: dict[str, list[float]] = {"meme": [], "ai": [], "other": []}
    for row in market_rows:
        sym = str(row.get("symbol") or "")
        if not sym:
            continue
        chg = float(row.get("change_24h_pct") or 0)
        buckets[sector_of_symbol(sym)].append(chg)
    avg = {
        k: (sum(v) / len(v) if v else 0.0)
        for k, v in buckets.items()
        if k != "other"
    }
    if not avg:
        return SectorBias()
    top_n = int(rot.get("top_n_sectors", 2))
    ranked = sorted(avg.items(), key=lambda kv: kv[1], reverse=True)
    hot = [k for k, v in ranked[:top_n] if v >= float(rot.get("min_avg_change_pct", 3))]
    return SectorBias(
        hot_sectors=hot,
        bonus=float(rot.get("score_bonus", 8)) if hot else 0.0,
        size_mult=float(rot.get("size_mult", 1.15)) if hot else 1.0,
    )


def sector_score_bonus(symbol: str, bias: SectorBias) -> float:
    if not bias.hot_sectors:
        return 0.0
    return bias.bonus if sector_of_symbol(symbol) in bias.hot_sectors else 0.0


def sector_size_multiplier(symbol: str, bias: SectorBias) -> float:
    if not bias.hot_sectors:
        return 1.0
    return bias.size_mult if sector_of_symbol(symbol) in bias.hot_sectors else 1.0


def hedge_intent_for_spot_buy(
    *,
    symbol: str,
    spot_score: float,
    config: dict[str, Any],
) -> dict[str, Any] | None:
    """现货入场不确定时，小单合约对冲（默认关闭）。"""
    hedge = _pm_cfg(config).get("hedge") or {}
    if not hedge.get("enabled", False):
        return None
    lo = float(hedge.get("min_spot_score", 58))
    hi = float(hedge.get("max_spot_score", 72))
    if not (lo <= float(spot_score) <= hi):
        return None
    return {
        "symbol": symbol,
        "side": str(hedge.get("hedge_side", "SHORT")).upper(),
        "margin_usdt": float(hedge.get("futures_margin_usdt", 50)),
        "reason": f"现货分{spot_score:.0f}落在不确定带[{lo:g},{hi:g}]，小单对冲",
        "alert_type": "SPOT_HEDGE",
        "score": float(spot_score),
    }
