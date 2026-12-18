"""爆拉指标计算。"""

from __future__ import annotations

from typing import Any

from core.indicators import (
    pct_change,
    rolling_24h_stats,
    volume_ratio,
    window_change,
)
from core.models import Candle, Market, PumpMetrics


def bars_for_minutes(target_minutes: int, interval_minutes: int) -> int:
    """把命名时间窗换算成当前 K 线根数；周期粗于目标时至少取 1 根。"""
    iv = max(1, int(interval_minutes or 1))
    return max(1, int(round(float(target_minutes) / iv)))


def compute_pump_metrics(
    candles: list[Candle],
    market: Market,
    pump_cfg: dict[str, Any],
    interval_minutes: int = 5,
) -> PumpMetrics:
    if not candles:
        return PumpMetrics()

    iv = max(1, int(interval_minutes or 5))
    b5 = bars_for_minutes(5, iv)
    b15 = bars_for_minutes(15, iv)
    b1h = bars_for_minutes(60, iv)
    b4h = bars_for_minutes(240, iv)

    last = candles[-1]
    # 单根 K 线内涨跌：用于近似「当前周期内」动量，不再假设一定是 5m
    change_1m = pct_change(last.open, last.close)
    change_5m = window_change(candles, b5)
    change_15m = window_change(candles, b15)
    change_1h = window_change(candles, b1h)
    change_4h = window_change(candles, b4h) if len(candles) >= b4h else 0.0
    change_24h, quote_vol, high, low = rolling_24h_stats(candles, iv)

    vr5 = volume_ratio(candles, b5)
    vr15 = volume_ratio(candles, b15)
    vr1h = volume_ratio(candles, b1h)
    vr4h = volume_ratio(candles, b4h)

    triggered: list[str] = []
    market_key = market.value
    thresholds = pump_cfg.get(market_key, pump_cfg.get("spot", {}))

    checks = [
        ("rolling_1m", change_1m, vr5, b5),
        ("rolling_5m", change_5m, vr5, b5),
        ("kline_15m", change_15m, vr15, b15),
        ("kline_1h", change_1h, vr1h, b1h),
        ("kline_4h", change_4h, vr4h, b4h),
    ]
    for name, chg, vr, _ in checks:
        cfg = thresholds.get(name, {})
        min_pct = cfg.get("min_price_change_pct", 999)
        min_vr = cfg.get("min_volume_ratio", 1.0)
        if chg >= min_pct and vr >= min_vr:
            triggered.append(name)

    cfg_24h = thresholds.get("kline_24h", {})
    if change_24h >= cfg_24h.get("min_price_change_pct", 999):
        triggered.append("kline_24h")

    return PumpMetrics(
        change_1m_pct=change_1m,
        change_5m_pct=change_5m,
        change_15m_pct=change_15m,
        change_1h_pct=change_1h,
        change_4h_pct=change_4h,
        change_24h_pct=change_24h,
        volume_ratio_5m=vr5,
        volume_ratio_15m=vr15,
        last_price=last.close,
        quote_volume_24h=quote_vol,
        high_24h=high,
        low_24h=low,
        triggered_windows=triggered,
    )


def has_pump_trigger(metrics: PumpMetrics) -> bool:
    return len(metrics.triggered_windows) > 0


def apply_gainer_scan_trigger(
    metrics: PumpMetrics,
    *,
    change_24h_pct: float,
    min_change_24h_pct: float,
) -> bool:
    """涨幅榜扫描：已有 pump 触发则通过；否则 24h 涨幅达标则视为 gainer_scan 触发。"""
    if has_pump_trigger(metrics):
        return True
    if change_24h_pct >= min_change_24h_pct:
        metrics.triggered_windows = [*metrics.triggered_windows, "gainer_scan"]
        metrics.change_24h_pct = change_24h_pct
        return True
    return False


_INTERVAL_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def interval_to_minutes(interval: str) -> int:
    return _INTERVAL_MINUTES.get(interval, 5)


def passes_tf_buy_confirm(
    metrics: PumpMetrics,
    buy_triggers: dict[str, Any],
    tf: str = "1h",
) -> bool:
    """长周期确认：kline 窗口触发或涨幅达标才允许买入。"""
    if tf == "1h" and not buy_triggers.get("require_1h_confirm", False):
        return True
    if tf == "4h" and not buy_triggers.get("require_4h_confirm", False):
        return True
    if tf == "4h":
        min_pct = float(buy_triggers.get("min_change_4h_pct", 8.0))
        if "kline_4h" in metrics.triggered_windows:
            return True
        return metrics.change_4h_pct >= min_pct
    min_pct = float(buy_triggers.get("min_change_1h_pct", 5.0))
    if "kline_1h" in metrics.triggered_windows:
        return True
    return metrics.change_1h_pct >= min_pct
