"""盈利管理：只吃趋势中间段利润。

核心原则（复盘与开仓必须遵循）：
1. 不吃开头：趋势刚启动、结构未确认时不开；等回撤到中段支撑/压力再进。
2. 只吃中段：顺大趋势、在均线附近的健康延伸区交易，赚趋势体的一段。
3. 不吃结尾：过热追高/末端延伸一律降仓或跳过；盈利后尽快分批锁定，不赌趋势走完。
4. 止损要早：硬止损按保证金收益率收紧，宁可少赚，不许深亏拖延。

合约短线：开仓即带紧止损；分批止盈 + 脉冲快盈；热点板块仅作加权，不改变中段原则。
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


def philosophy_text(config: dict[str, Any] | None = None) -> str:
    """盈利管理总纲文案（Dashboard / 复盘共用）。"""
    pm = _pm_cfg(config or {})
    custom = str(pm.get("philosophy") or "").strip()
    if custom:
        return custom
    return (
        "只吃趋势中间那一段利润：不吃开头、不吃结尾。"
        "开仓等结构确认后的回撤中段；过热末端不做；"
        "盈利分批锁定中段，硬止损按 ROE 早砍，禁止深亏拖延。"
    )


def effective_stop_loss_pct(
    config: dict[str, Any],
    market: str,
    fallback: float,
    *,
    leverage: int | None = None,
) -> float:
    """返回用于与「价格涨跌幅 %」比较的止损阈值。

    stop_loss_basis:
      - price: 配置值直接当价格 %（旧行为）
      - roe: 配置值按保证金收益率，换算 price% = roe% / leverage
    """
    style = market_style_cfg(config, market)
    if style.get("stop_loss_pct") is not None:
        raw = float(style["stop_loss_pct"])
    else:
        raw = float(fallback)
    basis = str(style.get("stop_loss_basis") or "price").strip().lower()
    if basis in ("roe", "margin", "equity"):
        lev = int(leverage or 0)
        if lev <= 0:
            fut = (config.get("trading") or {}).get("futures_paper") or {}
            lev = int(fut.get("default_leverage") or 5)
        lev = max(1, lev)
        return raw / float(lev)
    return raw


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
    peak_pnl_pct: float | None = None,
) -> ProfitAction | None:
    """分批止盈。

    现价达标直接触发；若峰值曾达标但现价回落，只要现价仍 ≥ peak_arm_min_mark_pnl_pct
    也补锁该档（防 mark 漏扫导致整仓止损）。
    """
    ladder = style_cfg.get("take_profit_ladder") or {}
    if not ladder.get("enabled", True):
        return None
    levels = list(ladder.get("levels") or [])
    taken_keys = _taken_keys(taken)
    peak = float(peak_pnl_pct) if peak_pnl_pct is not None else float(pnl_pct)
    arm_floor = float(ladder.get("peak_arm_min_mark_pnl_pct", 0.5))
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
        if close_pct <= 0:
            continue
        if pnl_pct >= need:
            return ProfitAction(
                alert_type="PARTIAL_TAKE_PROFIT",
                reason=f"分批止盈 浮盈{pnl_pct:+.1f}%≥{need:g}% 平{close_pct:g}%",
                close_pct=min(100.0, close_pct),
                level_key=key,
            )
        # 峰值曾过档、现价仍有一点浮盈 → 补锁（漏锁利修复）
        if peak >= need and pnl_pct >= arm_floor:
            return ProfitAction(
                alert_type="PARTIAL_TAKE_PROFIT",
                reason=(
                    f"分批止盈(峰值补锁) 峰值{peak:+.1f}%≥{need:g}% "
                    f"现价{pnl_pct:+.1f}%≥{arm_floor:g}% 平{close_pct:g}%"
                ),
                close_pct=min(100.0, close_pct),
                level_key=key,
            )
    return None


def evaluate_breakeven_after_peak(
    *,
    side: Side,
    pnl_pct: float,
    peak_pnl_pct: float,
    style_cfg: dict[str, Any],
    taken: set[str] | None = None,
) -> ProfitAction | None:
    """未分批前：峰值曾达 arm 后回到成本附近 → 保本平仓。"""
    be = style_cfg.get("breakeven_after_peak") or {}
    if not be.get("enabled", False):
        return None
    # 已分批走 breakeven_after_partial，避免重复
    if _taken_keys(taken):
        return None
    arm = float(be.get("arm_peak_pnl_pct", 1.5))
    buffer = float(be.get("buffer_pct", 0.2))
    if peak_pnl_pct < arm:
        return None
    if pnl_pct > buffer:
        return None
    return ProfitAction(
        alert_type="BREAKEVEN_STOP",
        reason=(
            f"峰值保本 峰值{peak_pnl_pct:+.1f}%≥{arm:g}% "
            f"现价{pnl_pct:+.1f}%≤{buffer:g}%"
        ),
        close_pct=100.0,
        level_key="breakeven_peak",
    )


def evaluate_stale_entry_exit(
    *,
    hold_minutes: float,
    peak_pnl_pct: float,
    style_cfg: dict[str, Any],
) -> ProfitAction | None:
    """开仓后一段时间几乎未红 → 时间止损（打一路亏）。"""
    stale = style_cfg.get("stale_entry_exit") or {}
    if not stale.get("enabled", False):
        return None
    max_min = float(stale.get("max_minutes", 45))
    min_peak = float(stale.get("min_peak_pnl_pct", 0.4))
    close_pct = float(stale.get("close_pct", 100))
    if hold_minutes < max_min:
        return None
    if peak_pnl_pct >= min_peak:
        return None
    return ProfitAction(
        alert_type="STALE_ENTRY_EXIT",
        reason=(
            f"时间止损 持仓{hold_minutes:.0f}m≥{max_min:g}m "
            f"峰值{peak_pnl_pct:+.1f}%<{min_peak:g}% 平{close_pct:g}%"
        ),
        close_pct=min(100.0, close_pct),
        level_key="stale_entry",
    )


def chase_entry_adjustment(
    *,
    side: str,
    rsi: float | None,
    change_1h_pct: float | None,
    config: dict[str, Any],
) -> tuple[float, str | None]:
    """泵跟多追高过滤。返回 (size_mult, skip_reason)；skip_reason 非空则跳过开仓。"""
    style = market_style_cfg(config, "futures")
    chase = style.get("chase_entry") or {}
    if not chase.get("enabled", False):
        return 1.0, None
    if str(side).upper() != "LONG":
        return 1.0, None
    rsi_v = float(rsi) if rsi is not None else None
    chg = float(change_1h_pct) if change_1h_pct is not None else None
    rsi_skip = float(chase.get("rsi_skip", 85))
    rsi_reduce = float(chase.get("rsi_reduce", 80))
    chg_skip = float(chase.get("change_1h_skip", 22))
    chg_reduce = float(chase.get("change_1h_reduce", 12))
    hot_mult = float(chase.get("size_mult_hot", 0.5))
    if rsi_v is not None and rsi_v >= rsi_skip:
        return 0.0, f"追高跳过 RSI{rsi_v:.0f}≥{rsi_skip:g}"
    if chg is not None and chg >= chg_skip:
        return 0.0, f"追高跳过 1h延伸{chg:+.1f}%≥{chg_skip:g}%"
    mult = 1.0
    reasons: list[str] = []
    if rsi_v is not None and rsi_v >= rsi_reduce:
        mult = min(mult, hot_mult)
        reasons.append(f"RSI{rsi_v:.0f}")
    if chg is not None and chg >= chg_reduce:
        mult = min(mult, hot_mult)
        reasons.append(f"1h{chg:+.1f}%")
    if mult < 1.0:
        return mult, f"追高降仓{'/'.join(reasons)} ×{mult:g}"
    return 1.0, None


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
    peak_pnl_pct: float | None = None,
    hold_minutes: float | None = None,
) -> list[ProfitAction]:
    """按优先级返回可执行动作（调用方取第一个）。"""
    style = market_style_cfg(config, "spot" if side == "spot" else "futures")
    actions: list[ProfitAction] = []
    peak = float(peak_pnl_pct) if peak_pnl_pct is not None else float(pnl_pct)
    if side != "spot":
        be_peak = evaluate_breakeven_after_peak(
            side=side,
            pnl_pct=pnl_pct,
            peak_pnl_pct=peak,
            style_cfg=style,
            taken=taken,
        )
        if be_peak:
            actions.append(be_peak)
        if hold_minutes is not None:
            stale = evaluate_stale_entry_exit(
                hold_minutes=float(hold_minutes),
                peak_pnl_pct=peak,
                style_cfg=style,
            )
            if stale:
                actions.append(stale)
    spike = evaluate_spike_scalp(
        candles, side=side, pnl_pct=pnl_pct, config=config, taken=taken
    )
    if spike:
        actions.append(spike)
    ladder = evaluate_ladder_take_profit(
        pnl_pct=pnl_pct,
        style_cfg=style,
        taken=taken,
        peak_pnl_pct=peak if side != "spot" else None,
    )
    if ladder:
        actions.append(ladder)
    core_grace = float(style.get("core_exit_min_hold_minutes", 20) or 0)
    allow_core = hold_minutes is None or float(hold_minutes) >= core_grace
    if allow_core:
        core = evaluate_core_trend_exit(
            candles, side=side, pnl_pct=pnl_pct, config=config
        )
        if core:
            actions.append(core)
    return actions


def sector_of_symbol(symbol: str) -> str:
    from core.market_sectors import is_ai_symbol, is_meme_symbol, is_stock_symbol

    if is_stock_symbol(symbol):
        return "stock"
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
    buckets: dict[str, list[float]] = {"meme": [], "ai": [], "stock": [], "other": []}
    for row in market_rows:
        sym = str(row.get("symbol") or "")
        if not sym:
            continue
        chg = float(row.get("change_24h_pct") or 0)
        buckets[sector_of_symbol(sym)].append(chg)
    # 股票永续不参与热点加仓（波动与加密不同，避免放大）
    avg = {
        k: (sum(v) / len(v) if v else 0.0)
        for k, v in buckets.items()
        if k not in ("other", "stock")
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
