"""技术指标计算。"""

from __future__ import annotations

import numpy as np

from core.models import Candle


def detect_ema_death_cross(
    closes: np.ndarray,
    *,
    fast_period: int = 20,
    slow_period: int = 50,
    skip_forming_bar: bool = False,
) -> bool:
    """收盘价下穿 EMA50，且 EMA20 下穿 EMA50（前一根 vs 当前根）。"""
    if skip_forming_bar:
        i, j = -3, -2
        need = slow_period + 3
    else:
        i, j = -2, -1
        need = slow_period + 2
    if len(closes) < need:
        return False
    ema_fast = ema(closes, fast_period)
    ema_slow = ema(closes, slow_period)
    prev_close = float(closes[i])
    curr_close = float(closes[j])
    prev_fast = float(ema_fast[i])
    curr_fast = float(ema_fast[j])
    prev_slow = float(ema_slow[i])
    curr_slow = float(ema_slow[j])
    price_cross_down = prev_close >= prev_slow and curr_close < curr_slow
    ema_cross_down = prev_fast >= prev_slow and curr_fast < curr_slow
    return price_cross_down and ema_cross_down


def ema(values: np.ndarray, period: int) -> np.ndarray:
    if len(values) == 0:
        return np.array([])
    alpha = 2 / (period + 1)
    out = np.empty(len(values))
    out[0] = values[0]
    for i in range(1, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    out = np.full(n, np.nan)
    if n < period + 1:
        return out
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))
    if avg_loss == 0:
        out[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        out[period] = 100 - 100 / (1 + rs)
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            out[i + 1] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[i + 1] = 100 - 100 / (1 + rs)
    return out


def macd(
    closes: np.ndarray,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if len(closes) < slow + signal:
        n = len(closes)
        nan = np.full(n, np.nan)
        return nan, nan, nan
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    macd_line = ema_fast - ema_slow
    signal_line = ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def obv(candles: list[Candle]) -> np.ndarray:
    if not candles:
        return np.array([])
    values = [0.0]
    for i in range(1, len(candles)):
        prev, cur = candles[i - 1], candles[i]
        if cur.close > prev.close:
            values.append(values[-1] + cur.volume)
        elif cur.close < prev.close:
            values.append(values[-1] - cur.volume)
        else:
            values.append(values[-1])
    return np.array(values)


def pct_change(open_price: float, close_price: float) -> float:
    if open_price <= 0:
        return 0.0
    return (close_price - open_price) / open_price * 100


def window_change(candles: list[Candle], n: int) -> float:
    if len(candles) < n:
        return 0.0
    window = candles[-n:]
    return pct_change(window[0].open, window[-1].close)


def volume_ratio(candles: list[Candle], n: int, baseline_mult: int = 12) -> float:
    if len(candles) < n + 1:
        return 0.0
    window = candles[-n:]
    baseline = candles[-(n * baseline_mult) : -n] if len(candles) > n * baseline_mult else candles[:-n]
    window_vol = sum(c.volume for c in window)
    if not baseline:
        return 0.0
    baseline_avg = sum(c.volume for c in baseline) / len(baseline)
    baseline_for_window = baseline_avg * n
    return window_vol / baseline_for_window if baseline_for_window > 0 else 0.0


def rolling_24h_stats(candles: list[Candle], interval_minutes: int = 5) -> tuple[float, float, float, float]:
    """返回 change_24h_pct, quote_volume_24h, high, low"""
    bars_24h = max(1, int(24 * 60 / interval_minutes))
    window = candles[-bars_24h:] if len(candles) >= bars_24h else candles
    if not window:
        return 0.0, 0.0, 0.0, 0.0
    open_p = window[0].open
    close_p = window[-1].close
    high = max(c.high for c in window)
    low = min(c.low for c in window)
    quote_vol = sum(c.quote_volume for c in window)
    change = pct_change(open_p, close_p)
    return change, quote_vol, high, low
