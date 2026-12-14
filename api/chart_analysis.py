"""K 线图表数据：OHLCV + 与评分体系一致的技术指标。"""

from __future__ import annotations

from core.timezone_util import parse_iso_to_utc_timestamp
from typing import Any

import numpy as np

from binance.rest_client import BinanceRestClient
from core.indicators import ema, macd, rsi
from core.models import Candle, Market
from core.patterns.builtin import BUILTIN_PATTERNS, detect_patterns
from core.klines_cache import get_cached_klines, get_cached_klines_parallel
from core.pump_detector import compute_pump_metrics
from api.pattern_catalog import pattern_labels_short

PATTERN_LABELS: dict[str, str] = pattern_labels_short()


def _series_points(times: list[int], values: np.ndarray) -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    for t, v in zip(times, values):
        if np.isnan(v):
            continue
        out.append({"time": t, "value": round(float(v), 6)})
    return out


def _parse_ts(iso: str) -> int | None:
    try:
        return parse_iso_to_utc_timestamp(iso)
    except (ValueError, TypeError, OSError):
        return None


def _pattern_markers(
    candles: list[Candle],
    times: list[int],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """标注全部已实现形态；仅 scoring.active 内的参与打分（marker.scoring=true）。"""
    pat_cfg = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
    )
    scoring_active = set(pat_cfg.get("active") or [])
    # 停用仍图表标注：对全部 builtin 跑检测
    chart_ids = list(BUILTIN_PATTERNS.keys())
    scores_map = pat_cfg.get("scores", {})
    params_map = pat_cfg.get("params", {})
    markers: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    start = max(0, len(candles) - 24)

    for i in range(start, len(candles)):
        window = candles[: i + 1]
        if len(window) < 2:
            continue
        for hit in detect_patterns(window, chart_ids, scores_map, params_map):
            key = (times[i], hit.pattern_id)
            if key in seen:
                continue
            seen.add(key)
            bull = hit.direction == "bull"
            in_scoring = hit.pattern_id in scoring_active
            # 打分启用：实心色；仅标注：半透明
            if bull:
                color = "#58a6ff" if in_scoring else "rgba(88,166,255,0.45)"
            else:
                color = "#f6465d" if in_scoring else "rgba(246,70,93,0.45)"
            markers.append(
                {
                    "time": times[i],
                    "position": "belowBar" if bull else "aboveBar",
                    "color": color,
                    "shape": "circle",
                    "text": PATTERN_LABELS.get(hit.pattern_id, hit.pattern_id[:4]),
                    "kind": "pattern",
                    "pattern_id": hit.pattern_id,
                    "scoring": in_scoring,
                }
            )
    return markers


def _alert_markers(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from core.alert_direction import direction_label_zh, infer_alert_direction

    markers: list[dict[str, Any]] = []
    for a in alerts:
        ts = _parse_ts(a.get("signal_time", ""))
        if ts is None:
            continue
        level = a.get("alert_level", "B")
        direction = a.get("direction") or infer_alert_direction(a.get("alert_type"))
        label = a.get("direction_label") or direction_label_zh(direction)
        if direction == "SHORT":
            color = "#ef5350"
            position, shape = "aboveBar", "arrowDown"
        elif direction == "EXIT_SHORT":
            # 平空 ≈ 买回，标在下方向上
            color = "#848e9c"
            position, shape = "belowBar", "arrowUp"
        elif direction == "EXIT_LONG":
            color = "#848e9c"
            position, shape = "aboveBar", "arrowDown"
        else:
            color = {"S": "#f0b90b", "A": "#0ecb81", "B": "#848e9c"}.get(level, "#848e9c")
            position, shape = "belowBar", "arrowUp"
        dir_bit = f"{label} " if label and label != "—" else ""
        markers.append(
            {
                "time": ts,
                "position": position,
                "color": color,
                "shape": shape,
                "text": f"{dir_bit}{level} {a.get('score', 0):.0f}".strip(),
                "kind": "alert",
                "alert_id": a.get("id"),
                "direction": direction,
            }
        )
    return markers


def _trade_markers(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for t in trades:
        ts = _parse_ts(t.get("signal_time", ""))
        if ts is None:
            continue
        side = str(t.get("side", "")).lower()
        order_no = str(t.get("order_no") or "")
        label = "B" if side == "buy" else "S"
        if order_no:
            label = order_no.replace("BUY", "B").replace("SELL", "S")[:16]
        markers.append(
            {
                "time": ts,
                "position": "belowBar" if side == "buy" else "aboveBar",
                "color": "#26a69a" if side == "buy" else "#ef5350",
                "shape": "arrowUp" if side == "buy" else "arrowDown",
                "text": label,
                "kind": "trade",
                "order_no": order_no or None,
            }
        )
    return markers


def _macd_cross_markers(times: list[int], hist: np.ndarray) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for i in range(1, len(times)):
        if np.isnan(hist[i]) or np.isnan(hist[i - 1]):
            continue
        if hist[i - 1] <= 0 < hist[i]:
            markers.append(
                {
                    "time": times[i],
                    "position": "belowBar",
                    "color": "#0ecb81",
                    "shape": "circle",
                    "text": "金叉",
                    "kind": "macd_cross",
                }
            )
        elif hist[i - 1] >= 0 > hist[i]:
            markers.append(
                {
                    "time": times[i],
                    "position": "aboveBar",
                    "color": "#f6465d",
                    "shape": "circle",
                    "text": "死叉",
                    "kind": "macd_cross",
                }
            )
    return markers


def _merge_candle_markers(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for g in groups:
        merged.extend(g)
    merged.sort(key=lambda m: (m["time"], m.get("kind", "")))
    return merged


def build_momentum_payload(
    candles: list[Candle],
    *,
    config: dict[str, Any],
    market: str = "spot",
    interval_minutes: int = 5,
) -> dict[str, Any]:
    mkt = Market.SPOT if market == "spot" else Market.USDT_M
    metrics = compute_pump_metrics(candles, mkt, config.get("pump", {}), interval_minutes)
    return {
        "change_1m_pct": round(metrics.change_1m_pct, 2),
        "change_5m_pct": round(metrics.change_5m_pct, 2),
        "change_15m_pct": round(metrics.change_15m_pct, 2),
        "change_1h_pct": round(metrics.change_1h_pct, 2),
        "volume_ratio_5m": round(metrics.volume_ratio_5m, 2),
        "triggered_windows": metrics.triggered_windows,
        "source_interval": "5m",
    }


def build_chart_payload(
    raw_klines: list[list[Any]],
    *,
    config: dict[str, Any],
    alerts: list[dict[str, Any]] | None = None,
    trades: list[dict[str, Any]] | None = None,
    momentum: dict[str, Any] | None = None,
    market: str = "spot",
    display_interval: str = "5m",
) -> dict[str, Any]:
    candles = [Candle.from_kline(k) for k in raw_klines]
    times = [int(k[0]) // 1000 for k in raw_klines]
    ind_cfg = config.get("indicators", {})
    ema_periods = ind_cfg.get("ema", [20, 50])
    rsi_period = ind_cfg.get("rsi_period", 14)
    macd_cfg = ind_cfg.get("macd", [12, 26, 9])

    closes = np.array([c.close for c in candles])
    ema20 = ema(closes, ema_periods[0]) if len(closes) else np.array([])
    ema50 = ema(closes, ema_periods[1]) if len(closes) >= ema_periods[1] else np.array([])
    rsi_vals = rsi(closes, rsi_period)
    macd_line, signal_line, hist = macd(closes, *macd_cfg)

    if momentum is None:
        mkt = Market.SPOT if market == "spot" else Market.USDT_M
        momentum = build_momentum_payload(
            candles, config=config, market=market, interval_minutes=5
        )

    volume = [
        {
            "time": times[i],
            "value": candles[i].volume,
            "color": "#0ecb81" if candles[i].close >= candles[i].open else "#f6465d",
        }
        for i in range(len(candles))
    ]

    candle_markers = _merge_candle_markers(
        _pattern_markers(candles, times, config),
        _alert_markers(alerts or []),
        _trade_markers(trades or []),
    )
    macd_markers = _macd_cross_markers(times, hist)

    return {
        "display_interval": display_interval,
        "klines": [
            {
                "time": times[i],
                "open": candles[i].open,
                "high": candles[i].high,
                "low": candles[i].low,
                "close": candles[i].close,
            }
            for i in range(len(candles))
        ],
        "volume": volume,
        "ema20": _series_points(times, ema20),
        "ema50": _series_points(times, ema50),
        "rsi": _series_points(times, rsi_vals),
        "macd": {
            "line": _series_points(times, macd_line),
            "signal": _series_points(times, signal_line),
            "histogram": [
                {
                    "time": times[i],
                    "value": round(float(hist[i]), 6),
                    "color": "#0ecb81" if hist[i] >= 0 else "#f6465d",
                }
                for i in range(len(times))
                if not np.isnan(hist[i])
            ],
            "markers": macd_markers,
        },
        "momentum": momentum,
        "indicators_meta": {
            "ema_periods": ema_periods,
            "rsi_period": rsi_period,
            "macd": macd_cfg,
            "rsi_overbought": config.get("scoring", {})
            .get("dimensions", {})
            .get("technical", {})
            .get("penalty_rsi_above", 92),
        },
        "markers": candle_markers,
    }


def fetch_chart_klines_phase(
    rest: BinanceRestClient,
    symbol: str,
    *,
    interval: str = "5m",
    market: str = "spot",
    limit: int = 200,
) -> dict[str, Any]:
    """仅 OHLCV + volume — 快速首屏。"""
    sym = symbol.upper()
    raw = get_cached_klines(rest, sym, interval, market=market, limit=limit)
    candles = [Candle.from_kline(k) for k in raw]
    times = [int(k[0]) // 1000 for k in raw]
    volume = [
        {
            "time": times[i],
            "value": candles[i].volume,
            "color": "#0ecb81" if candles[i].close >= candles[i].open else "#f6465d",
        }
        for i in range(len(candles))
    ]
    return {
        "phase": "klines",
        "display_interval": interval,
        "klines": [
            {
                "time": times[i],
                "open": candles[i].open,
                "high": candles[i].high,
                "low": candles[i].low,
                "close": candles[i].close,
            }
            for i in range(len(candles))
        ],
        "volume": volume,
        "ema20": [],
        "ema50": [],
        "rsi": [],
        "macd": {"line": [], "signal": [], "histogram": [], "markers": []},
        "markers": [],
        "momentum": None,
        "indicators_meta": None,
    }


def fetch_chart_payload(
    rest: BinanceRestClient,
    config: dict[str, Any],
    symbol: str,
    *,
    interval: str = "5m",
    market: str = "spot",
    limit: int = 200,
    alerts: list[dict[str, Any]] | None = None,
    trades: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    sym = symbol.upper()
    if interval == "5m":
        raw = get_cached_klines(rest, sym, interval, market=market, limit=limit)
        candles5 = [Candle.from_kline(k) for k in raw[-72:]]
        momentum = build_momentum_payload(candles5, config=config, market=market, interval_minutes=5)
    else:
        raw, raw5 = get_cached_klines_parallel(
            rest,
            (sym, interval, market, limit),
            (sym, "5m", market, 72),
        )
        candles5 = [Candle.from_kline(k) for k in raw5]
        momentum = build_momentum_payload(candles5, config=config, market=market, interval_minutes=5)

    return build_chart_payload(
        raw,
        config=config,
        alerts=alerts,
        trades=trades,
        momentum=momentum,
        market=market,
        display_interval=interval,
    ) | {"phase": "full"}
