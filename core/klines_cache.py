"""K 线短 TTL 内存缓存 — 降低图表页重复 Binance 请求。"""

from __future__ import annotations

import time
from threading import Lock
from typing import Any

_CACHE: dict[tuple[str, str, str, int], tuple[float, list[list[Any]]]] = {}
_LOCK = Lock()
TTL_SECONDS = 45.0


def get_cached_klines(
    rest: Any,
    symbol: str,
    interval: str,
    *,
    market: str = "spot",
    limit: int = 200,
) -> list[list[Any]]:
    key = (symbol.upper(), interval, market, limit)
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < TTL_SECONDS:
            return hit[1]

    data = rest.get_klines(symbol, interval, market=market, limit=limit)
    with _LOCK:
        _CACHE[key] = (now, data)
    return data


def get_cached_klines_parallel(
    rest: Any,
    *requests: tuple[str, str, str, int],
) -> list[list[list[Any]]]:
    """并行拉取多组 K 线（共享一次 throttle）。"""
    if not requests:
        return []
    if len(requests) == 1:
        sym, iv, mkt, lim = requests[0]
        return [get_cached_klines(rest, sym, iv, market=mkt, limit=lim)]

    missing: list[tuple[str, str, str, int]] = []
    results: dict[tuple[str, str, str, int], list[list[Any]]] = {}
    now = time.monotonic()
    with _LOCK:
        for req in requests:
            hit = _CACHE.get(req)
            if hit and now - hit[0] < TTL_SECONDS:
                results[req] = hit[1]
            else:
                missing.append(req)

    if missing:
        fetched = rest.get_klines_parallel(
            [(sym, iv, mkt, lim) for sym, iv, mkt, lim in missing]
        )
        with _LOCK:
            for req, data in zip(missing, fetched):
                _CACHE[req] = (time.monotonic(), data)
                results[req] = data

    return [results[req] for req in requests]
