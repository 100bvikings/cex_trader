"""合约持仓巡检 — 多空对称止盈止损；分批/脉冲止盈；支撑压力失效果断止损。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from binance.rest_client import BinanceRestClient
from core.indicators import ma_invalidated
from core.models import AlertLevel, Candle, Market, ScoreBreakdown
from core.profit_management import effective_stop_loss_pct, evaluate_profit_actions
from core.sell_detector import SellSignal

logger = logging.getLogger(__name__)


@dataclass
class FuturesPatrolHit:
    sell: SellSignal
    position: dict[str, Any]
    mark_price: float


def _parse_entry(entry_time: Any) -> datetime:
    try:
        dt = datetime.fromisoformat(str(entry_time).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _pnl_pct(side: str, entry: float, mark: float) -> float:
    if entry <= 0:
        return 0.0
    if side == "SHORT":
        return (entry - mark) / entry * 100
    return (mark - entry) / entry * 100


def _raise_extremes_from_candles(
    *,
    side: str,
    entry: float,
    peak: float,
    trough: float,
    candles: list[Candle],
    entry_dt: datetime,
) -> tuple[float, float]:
    """用 K 线 high/low 抬峰值/压谷值，避免仅靠 mark 漏记 MFE。"""
    entry_ms = int(entry_dt.timestamp() * 1000)
    highs: list[float] = []
    lows: list[float] = []
    for c in candles:
        # open_time 可能是 ms 或已是秒级；Candle 通常是 ms
        t = int(c.open_time or 0)
        if t > 0 and t < 10_000_000_000:
            t *= 1000
        if t and t + 1 < entry_ms:
            continue
        if c.high and c.high > 0:
            highs.append(float(c.high))
        if c.low and c.low > 0:
            lows.append(float(c.low))
    if side == "LONG" and highs:
        peak = max(peak, entry, max(highs))
    if side == "SHORT" and lows:
        trough = min(trough, entry, min(lows))
    # 对称：多头也记 trough、空头也记 peak，供回撤参考
    if highs:
        peak = max(peak, max(highs))
    if lows:
        trough = min(trough, min(lows))
    return peak, trough


def evaluate_futures_positions(
    *,
    positions: list[dict[str, Any]],
    rest: BinanceRestClient,
    risk: dict[str, Any],
    db: Any,
    signal_time: datetime | None = None,
    config: dict[str, Any] | None = None,
) -> list[FuturesPatrolHit]:
    """对 USDT-M 持仓做硬规则平仓检测，并更新 peak/trough。"""
    if not positions:
        return []
    now = signal_time or datetime.now(timezone.utc)
    hits: list[FuturesPatrolHit] = []
    hard = bool(risk.get("hard_rules_override", True))
    tp = risk.get("take_profit_pct")
    cfg = config or {}
    trail_default = float(risk.get("trailing_stop_pct", 12))
    max_hold = float(risk.get("max_hold_hours", 48))
    min_peak_arm = float(risk.get("min_peak_arm_pct") or risk.get("min_trail_profit_pct") or 0)
    ma_inv = risk.get("ma_invalidation") or {}
    ma_inv_enabled = bool(ma_inv.get("enabled", True))
    # 合约偏短线：默认更短持仓上限可被 profit_management.futures.max_hold_hours 覆盖
    fut_style = (cfg.get("trading") or {}).get("profit_management", {}).get("futures") or {}
    fut_paper = (cfg.get("trading") or {}).get("futures_paper") or {}
    default_lev = int(fut_paper.get("default_leverage") or 5)
    if fut_style.get("max_hold_hours") is not None:
        max_hold = float(fut_style["max_hold_hours"])
    scalp_default_hold = float(
        ((cfg.get("trading") or {}).get("scalp_reversal") or {})
        .get("default_max_hold_hours", 4)
    )

    symbols = sorted({p["symbol"] for p in positions})
    marks = rest.get_futures_prices(symbols)

    for pos in positions:
        symbol = pos["symbol"]
        mark = float(marks.get(symbol) or 0)
        if mark <= 0:
            continue
        side = str(pos.get("position_side") or "LONG").upper()
        if side not in ("LONG", "SHORT"):
            side = "LONG"
        entry = float(pos["entry_price"])
        pnl = _pnl_pct(side, entry, mark)
        peak = float(pos.get("peak_price") or entry)
        trough = float(pos.get("trough_price") or entry)

        if mark > peak:
            peak = mark
            pos["peak_price"] = peak
        if mark < trough:
            trough = mark
            pos["trough_price"] = trough

        entry_dt = _parse_entry(pos.get("entry_time"))
        hold_minutes = max(0.0, (now - entry_dt).total_seconds() / 60.0)
        reason: str | None = None
        alert_type = "SELL_SOFT"
        close_pct = 100.0
        level_key: str | None = None
        trail = trail_default
        # 快进快出单：优先用开仓时写入的 max_hold（monitor 注入 _pos_meta）
        pos_hold = max_hold
        meta = pos.get("_pos_meta")
        if isinstance(meta, dict) and meta.get("max_hold_hours") is not None:
            pos_hold = float(meta["max_hold_hours"])
        elif isinstance(meta, dict) and meta.get("style") == "scalp":
            pos_hold = scalp_default_hold

        # 巡检 K 线：抬峰值 + 盈利动作共用，减少漏锁利
        patrol_candles: list[Candle] = []
        if hard and cfg:
            try:
                patrol_candles = fetch_futures_candles(
                    rest,
                    symbol,
                    interval=str(fut_style.get("patrol_interval", "15m")),
                    limit=int(fut_style.get("patrol_kline_limit", 80)),
                )
                peak, trough = _raise_extremes_from_candles(
                    side=side,
                    entry=entry,
                    peak=peak,
                    trough=trough,
                    candles=patrol_candles,
                    entry_dt=entry_dt,
                )
                pos["peak_price"] = peak
                pos["trough_price"] = trough
            except Exception as exc:
                logger.debug("Futures patrol candles %s failed: %s", symbol, exc)

        if side == "SHORT":
            peak_pnl = (entry - trough) / entry * 100 if entry > 0 else 0.0
        else:
            peak_pnl = (peak - entry) / entry * 100 if entry > 0 else 0.0

        if hard:
            # 仓位杠杆（无则用默认）换算 ROE 止损
            pos_lev = int(pos.get("leverage") or default_lev or 5)
            pos_sl = effective_stop_loss_pct(
                cfg,
                "futures",
                float(risk.get("stop_loss_pct", 8)),
                leverage=pos_lev,
            )
            # 开仓宽限期：给 1h 结构单喘息，避免开完当根就被 MA 失效砍掉
            ma_grace = float(ma_inv.get("min_hold_minutes", 20) or 0)
            if (
                ma_inv_enabled
                and reason is None
                and hold_minutes >= ma_grace
            ):
                try:
                    iv = str(ma_inv.get("interval", "1h"))
                    limit = int(ma_inv.get("kline_limit", 80))
                    candles = fetch_futures_candles(rest, symbol, interval=iv, limit=limit)
                    if ma_invalidated(
                        candles,
                        side=side,
                        period=int(ma_inv.get("period", 25)),
                        kind=str(ma_inv.get("kind", "sma")),
                        break_tol_pct=float(ma_inv.get("break_tol_pct", 0.3)),
                    ):
                        reason = (
                            f"合约均线失效止损 {pnl:+.1f}% "
                            f"(MA{ma_inv.get('period', 25)} {side})"
                        )
                        alert_type = "FUT_MA_INVALIDATION"
                except Exception as exc:
                    logger.debug("Futures MA invalidation check %s failed: %s", symbol, exc)

            # 已有分批/脉冲后：保本止损（回到成本附近即平剩余），避免赢家变整仓止损
            taken_early = set(pos.get("_partial_taken") or [])
            be_cfg = fut_style.get("breakeven_after_partial") or {}
            be_enabled = bool(be_cfg.get("enabled", True))
            be_buffer = float(be_cfg.get("buffer_pct", 0.2))
            effective_sl = pos_sl
            if be_enabled and taken_early:
                # 价格相对开仓的浮盈% ≤ buffer 即视为失守成本区
                effective_sl = min(pos_sl, max(0.0, be_buffer))

            # 分批后移动止盈更紧（专治底仓回吐）
            trail = trail_default
            after_partial_trail = fut_style.get("trailing_after_partial_pct")
            if taken_early and after_partial_trail is not None:
                try:
                    trail = min(trail, float(after_partial_trail))
                except (TypeError, ValueError):
                    pass

            # 未分批：峰值曾达标后失守成本 → 收紧止损到 buffer（与 profit 动作双保险）
            be_peak_cfg = fut_style.get("breakeven_after_peak") or {}
            if (
                reason is None
                and be_peak_cfg.get("enabled", False)
                and not taken_early
                and peak_pnl >= float(be_peak_cfg.get("arm_peak_pnl_pct", 1.5))
            ):
                peak_buf = float(be_peak_cfg.get("buffer_pct", 0.2))
                effective_sl = min(effective_sl, max(0.0, peak_buf))

            if reason is None and pnl <= -effective_sl:
                if be_enabled and taken_early and effective_sl < pos_sl:
                    reason = f"合约保本止损 {pnl:+.1f}%（已分批）"
                    alert_type = "FUT_BREAKEVEN_STOP"
                elif (
                    be_peak_cfg.get("enabled", False)
                    and not taken_early
                    and peak_pnl >= float(be_peak_cfg.get("arm_peak_pnl_pct", 1.5))
                    and effective_sl < pos_sl
                ):
                    reason = f"合约峰值保本止损 {pnl:+.1f}%（峰值{peak_pnl:+.1f}%）"
                    alert_type = "FUT_BREAKEVEN_STOP"
                else:
                    reason = f"合约止损 {pnl:+.1f}%（价）"
                    alert_type = "FUT_STOP_LOSS"

            # 分批/脉冲/底仓/时间止损（开仓即进入可止盈状态）
            if reason is None and cfg:
                try:
                    candles = patrol_candles or fetch_futures_candles(
                        rest,
                        symbol,
                        interval=str(fut_style.get("patrol_interval", "15m")),
                        limit=int(fut_style.get("patrol_kline_limit", 80)),
                    )
                    taken = set(pos.get("_partial_taken") or [])
                    actions = evaluate_profit_actions(
                        candles,
                        side="LONG" if side == "LONG" else "SHORT",
                        pnl_pct=pnl,
                        config=cfg,
                        taken=taken,
                        peak_pnl_pct=peak_pnl,
                        hold_minutes=hold_minutes,
                    )
                    if actions:
                        act = actions[0]
                        reason = act.reason
                        alert_type = (
                            act.alert_type
                            if act.alert_type.startswith("FUT_")
                            else f"FUT_{act.alert_type}"
                        )
                        close_pct = float(act.close_pct)
                        level_key = act.level_key
                except Exception as exc:
                    logger.debug("Futures profit mgmt %s failed: %s", symbol, exc)

            if reason is None and tp is not None and float(tp) < 9000 and pnl >= float(tp):
                reason = f"合约止盈 {pnl:+.1f}%"
                alert_type = "FUT_TAKE_PROFIT"
            elif reason is None:
                if side == "LONG" and peak > entry:
                    trail_peak_pnl = (peak - entry) / entry * 100
                    if trail_peak_pnl >= min_peak_arm:
                        dd = (peak - mark) / peak * 100
                        if trail < 9000 and dd >= trail:
                            reason = f"合约移动止盈 峰值回撤{dd:.1f}%"
                            alert_type = "FUT_TRAILING_STOP"
                elif side == "SHORT" and trough < entry:
                    trough_pnl = (entry - trough) / entry * 100
                    if trough_pnl >= min_peak_arm:
                        bounce = (mark - trough) / trough * 100 if trough > 0 else 0
                        if trail < 9000 and bounce >= trail:
                            reason = f"合约移动止盈 谷值反弹{bounce:.1f}%"
                            alert_type = "FUT_TRAILING_STOP"
            if reason is None and now - entry_dt >= timedelta(hours=pos_hold):
                tag = "快进快出超时" if pos_hold < max_hold else "合约超时平仓"
                reason = f"{tag} {pnl:+.1f}% ({pos_hold:g}h)"
                alert_type = "FUT_TIME_STOP"

        if not reason:
            continue

        sell = SellSignal(
            symbol=symbol,
            market=Market.USDT_M,
            alert_type=alert_type,
            level=AlertLevel.A,
            score=ScoreBreakdown(
                total=100.0,
                details={
                    "hard_rule": True,
                    "pnl_pct": round(pnl, 2),
                    "peak_pnl_pct": round(peak_pnl, 2),
                    "side": side,
                    "close_pct": close_pct,
                    "level_key": level_key,
                    "entry_price": entry,
                    "mark_price": mark,
                    "peak_price": peak,
                    "trough_price": trough,
                    "hold_minutes": round(hold_minutes, 1),
                    "partial_taken": sorted(set(pos.get("_partial_taken") or [])),
                    "trail_pct_used": trail if hard else trail_default,
                },
            ),
            price=mark,
            reason=reason,
            signal_time=now,
            hard_rule=True,
            close_pct=close_pct,
            level_key=level_key,
        )
        hits.append(FuturesPatrolHit(sell=sell, position=pos, mark_price=mark))

    return hits


def fetch_futures_candles(
    rest: BinanceRestClient, symbol: str, interval: str = "5m", limit: int = 72
) -> list[Candle]:
    raw = rest.get_klines(symbol, interval, market="usdt_m", limit=limit)
    return [Candle.from_kline(k) for k in raw]
