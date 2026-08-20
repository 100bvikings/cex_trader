"""图表 payload 与 symbol 元数据短 TTL 缓存。"""

from __future__ import annotations

import time
from threading import Lock
from typing import Any

_LOCK = Lock()
_CHART: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}
_SYMBOL_META: dict[str, tuple[float, dict[str, Any]]] = {}
CHART_TTL_SECONDS = 120.0
SYMBOL_META_TTL_SECONDS = 60.0


def configure_chart_cache(*, chart_ttl: float | None = None, symbol_meta_ttl: float | None = None) -> None:
    global CHART_TTL_SECONDS, SYMBOL_META_TTL_SECONDS
    if chart_ttl is not None and chart_ttl > 0:
        CHART_TTL_SECONDS = float(chart_ttl)
    if symbol_meta_ttl is not None and symbol_meta_ttl > 0:
        SYMBOL_META_TTL_SECONDS = float(symbol_meta_ttl)


def get_chart_payload(key: tuple[str, ...]) -> dict[str, Any] | None:
    now = time.monotonic()
    with _LOCK:
        hit = _CHART.get(key)
        if hit and now - hit[0] < CHART_TTL_SECONDS:
            return hit[1]
    return None


def set_chart_payload(key: tuple[str, ...], payload: dict[str, Any]) -> None:
    with _LOCK:
        _CHART[key] = (time.monotonic(), payload)


def get_symbol_meta(symbol: str) -> dict[str, Any] | None:
    now = time.monotonic()
    sym = symbol.upper()
    with _LOCK:
        hit = _SYMBOL_META.get(sym)
        if hit and now - hit[0] < SYMBOL_META_TTL_SECONDS:
            return hit[1]
    return None


def set_symbol_meta(symbol: str, meta: dict[str, Any]) -> None:
    with _LOCK:
        _SYMBOL_META[symbol.upper()] = (time.monotonic(), meta)
