"""行情扩展指标：市值缓存、历史高低价。"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_COINGECKO_URL = "https://api.coingecko.com/api/v3/coins/markets"
_CAP_CACHE: dict[str, float] = {}
_CAP_CACHE_AT = 0.0
_CAP_CACHE_TTL = 3600.0


def refresh_market_cap_cache() -> dict[str, float]:
    """从 CoinGecko 批量拉取市值，按 symbol  uppercase 索引（取同 symbol 最大市值）。"""
    global _CAP_CACHE, _CAP_CACHE_AT
    now = time.monotonic()
    if _CAP_CACHE and now - _CAP_CACHE_AT < _CAP_CACHE_TTL:
        return _CAP_CACHE

    caps: dict[str, float] = {}
    try:
        with httpx.Client(timeout=30.0) as client:
            for page in range(1, 11):
                resp = client.get(
                    _COINGECKO_URL,
                    params={
                        "vs_currency": "usd",
                        "order": "market_cap_desc",
                        "per_page": 250,
                        "page": page,
                        "sparkline": "false",
                    },
                )
                if resp.status_code == 429:
                    logger.warning("CoinGecko rate limited, using stale market cap cache")
                    break
                resp.raise_for_status()
                rows = resp.json()
                if not rows:
                    break
                for row in rows:
                    sym = str(row.get("symbol", "")).upper()
                    cap = row.get("market_cap")
                    if not sym or cap is None:
                        continue
                    val = float(cap)
                    caps[sym] = max(caps.get(sym, 0.0), val)
                time.sleep(0.6)
    except Exception as exc:
        logger.warning("Market cap cache refresh failed: %s", exc)
        if _CAP_CACHE:
            return _CAP_CACHE
        return caps

    if caps:
        _CAP_CACHE = caps
        _CAP_CACHE_AT = now
    return _CAP_CACHE or caps


def lookup_market_cap(symbol: str, cache: dict[str, float] | None = None) -> float | None:
    base = symbol.upper().removesuffix("USDT")
    caps = cache if cache is not None else _CAP_CACHE
    return caps.get(base)


def compute_ath_atl_from_klines(klines: list[list[Any]]) -> tuple[float | None, float | None]:
    if not klines:
        return None, None
    highs = [float(k[2]) for k in klines if len(k) > 3]
    lows = [float(k[3]) for k in klines if len(k) > 3]
    if not highs or not lows:
        return None, None
    return max(highs), min(lows)


def fetch_ath_atl(rest: Any, symbol: str, *, market: str = "spot") -> tuple[float | None, float | None]:
    try:
        klines = rest.get_klines(symbol, "1d", market=market, limit=1500)
        return compute_ath_atl_from_klines(klines)
    except Exception as exc:
        logger.debug("ATH/ATL fetch failed for %s: %s", symbol, exc)
        return None, None


def from_ath_pct(price: float, ath_price: float | None) -> float | None:
    if ath_price is None or ath_price <= 0:
        return None
    return (price / ath_price - 1.0) * 100.0

