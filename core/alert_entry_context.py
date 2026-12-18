"""告警跟多的短周期入场上下文：真实 15m RSI / 1h 涨幅，以及高分追高后的回撤开多。

打分/发现可用 4h（或其它发现周期），但追高过滤与回撤开仓必须用真实短周期，
避免在 4h K 线上把「12 根」误当成 1h。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from core.indicators import rsi as rsi_indicator
from core.indicators import window_change
from core.models import Candle
from core.profit_management import chase_entry_adjustment, market_style_cfg


def bars_for_minutes(target_minutes: int, interval_minutes: int) -> int:
    iv = max(1, int(interval_minutes or 1))
    return max(1, int(round(float(target_minutes) / iv)))


def true_change_pct(candles: list[Candle], *, lookback_bars: int) -> float:
    if lookback_bars <= 0:
        return 0.0
    return float(window_change(candles, lookback_bars))


def true_rsi(candles: list[Candle], *, period: int = 14) -> float | None:
    if len(candles) < period + 2:
        return None
    closes = np.array([float(c.close) for c in candles], dtype=float)
    vals = rsi_indicator(closes, period)
    cur = float(vals[-1])
    if np.isnan(cur):
        return None
    return cur


def short_tf_chase_metrics(
    *,
    candles_rsi: list[Candle],
    candles_change: list[Candle],
    rsi_interval_minutes: int = 15,
    change_interval_minutes: int = 60,
    rsi_period: int = 14,
) -> dict[str, float | None]:
    """从短周期 K 线提取追高过滤用的 RSI 与真实 1h 涨幅。"""
    chg_bars = bars_for_minutes(60, change_interval_minutes)
    # 若 change 周期本身就是 1h，1 根即可；若是 15m 则 4 根。
    return {
        "rsi": true_rsi(candles_rsi, period=rsi_period),
        "change_1h_pct": true_change_pct(candles_change, lookback_bars=chg_bars),
        "rsi_interval_minutes": float(rsi_interval_minutes),
        "change_interval_minutes": float(change_interval_minutes),
    }


def alert_follow_entry_cfg(config: dict[str, Any]) -> dict[str, Any]:
    long_trig = (
        (config.get("trading") or {})
        .get("futures_paper", {})
        .get("open_triggers", {})
        .get("long", {})
        or {}
    )
    return dict(long_trig.get("entry") or {})


def chase_metric_intervals(config: dict[str, Any]) -> tuple[str, str]:
    """返回 (rsi_interval, change_interval)，默认 15m / 1h。"""
    entry = alert_follow_entry_cfg(config)
    chase = market_style_cfg(config, "futures").get("chase_entry") or {}
    rsi_iv = str(entry.get("chase_rsi_interval") or chase.get("rsi_interval") or "15m")
    chg_iv = str(entry.get("chase_change_interval") or chase.get("change_interval") or "1h")
    return rsi_iv, chg_iv


def note_long_pullback(
    store: dict[str, dict[str, Any]],
    *,
    symbol: str,
    price: float,
    score: float,
    signal_time: datetime,
    alert_type: str,
    alert_level: str,
    reason: str,
    config: dict[str, Any],
    rsi: float | None = None,
    change_1h_pct: float | None = None,
) -> None:
    """高分告警因追高跳过时，登记回撤开多候选。"""
    entry = alert_follow_entry_cfg(config)
    pb = entry.get("pullback") or {}
    if not pb.get("enabled", True):
        return
    if float(price) <= 0 or float(score) <= 0:
        return
    prev = store.get(symbol)
    if prev and float(price) <= float(prev.get("peak_price") or 0):
        store[symbol] = {
            **prev,
            "time": signal_time,
            "score": max(float(prev.get("score") or 0), float(score)),
            "alert_type": alert_type,
            "alert_level": alert_level,
            "skip_reason": reason,
            "rsi": rsi if rsi is not None else prev.get("rsi"),
            "change_1h_pct": (
                change_1h_pct if change_1h_pct is not None else prev.get("change_1h_pct")
            ),
        }
        return
    store[symbol] = {
        "time": signal_time,
        "peak_price": float(price),
        "score": float(score),
        "alert_type": alert_type,
        "alert_level": alert_level,
        "skip_reason": reason,
        "rsi": rsi,
        "change_1h_pct": change_1h_pct,
    }


def update_long_pullback_peak(
    store: dict[str, dict[str, Any]], symbol: str, price: float
) -> None:
    prev = store.get(symbol)
    if not prev:
        return
    if float(price) > float(prev.get("peak_price") or 0):
        prev["peak_price"] = float(price)


def check_long_pullback(
    store: dict[str, dict[str, Any]],
    *,
    symbol: str,
    price: float,
    now: datetime,
    config: dict[str, Any],
    rsi: float | None = None,
    change_1h_pct: float | None = None,
) -> dict[str, Any] | None:
    """泵后短周期回撤且追高过滤通过时，返回开多意图明细。"""
    entry = alert_follow_entry_cfg(config)
    pb = entry.get("pullback") or {}
    if not pb.get("enabled", True):
        return None
    prev = store.get(symbol)
    if not prev:
        return None

    signal_time = prev.get("time")
    if isinstance(signal_time, str):
        try:
            signal_time = datetime.fromisoformat(signal_time.replace("Z", "+00:00"))
        except ValueError:
            store.pop(symbol, None)
            return None
    if isinstance(signal_time, datetime) and signal_time.tzinfo is None:
        signal_time = signal_time.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if not isinstance(signal_time, datetime):
        store.pop(symbol, None)
        return None

    max_wait = float(pb.get("max_wait_minutes", 90))
    if max_wait > 0 and now - signal_time > timedelta(minutes=max_wait):
        store.pop(symbol, None)
        return None

    peak = float(prev.get("peak_price") or 0)
    if peak <= 0 or price <= 0:
        return None
    pullback = (peak - price) / peak * 100.0
    need = float(pb.get("min_pullback_pct", 3.0))
    if pullback < need:
        update_long_pullback_peak(store, symbol, price)
        return None

    cool_rsi = pb.get("cool_rsi_below")
    if cool_rsi is not None and rsi is not None and float(rsi) >= float(cool_rsi):
        update_long_pullback_peak(store, symbol, price)
        return None

    size_mult, chase_note = chase_entry_adjustment(
        side="LONG",
        rsi=rsi,
        change_1h_pct=change_1h_pct,
        config=config,
    )
    if size_mult <= 0:
        update_long_pullback_peak(store, symbol, price)
        return None

    intent = {
        "symbol": symbol,
        "price": float(price),
        "score": float(prev.get("score") or 0),
        "alert_type": str(prev.get("alert_type") or "PUMP_USDT_M"),
        "alert_level": str(prev.get("alert_level") or "A"),
        "size_mult": float(size_mult),
        "pullback_pct": float(pullback),
        "peak_price": peak,
        "rsi": rsi,
        "change_1h_pct": change_1h_pct,
        "chase_note": chase_note,
        "reason": (
            f"告警回撤开多 回撤{pullback:.1f}%≥{need:g}% "
            f"peak={peak:.6g} score={float(prev.get('score') or 0):.1f}"
        ),
        "signal_time": signal_time,
    }
    store.pop(symbol, None)
    return intent
