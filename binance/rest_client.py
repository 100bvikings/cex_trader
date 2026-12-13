"""Binance REST API（Spot + USDT-M）。"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import httpx


class BinanceRestClient:
    def __init__(
        self,
        spot_base_url: str,
        futures_base_url: str,
        request_delay: float = 0.05,
    ) -> None:
        self.spot_base_url = spot_base_url.rstrip("/")
        self.futures_base_url = futures_base_url.rstrip("/")
        self.request_delay = request_delay
        self._client = httpx.Client(timeout=30.0)
        self._last_request = 0.0

    def close(self) -> None:
        self._client.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.request_delay:
            time.sleep(self.request_delay - elapsed)
        self._last_request = time.monotonic()

    def _get(self, base: str, path: str, params: dict[str, Any] | None = None) -> Any:
        self._throttle()
        return self._get_no_throttle(base, path, params)

    def _get_no_throttle(self, base: str, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = self._client.get(f"{base}{path}", params=params)
        resp.raise_for_status()
        return resp.json()

    def get_klines(
        self,
        symbol: str,
        interval: str,
        *,
        market: str = "spot",
        start_ms: int | None = None,
        end_ms: int | None = None,
        limit: int = 1500,
    ) -> list[list[Any]]:
        params: dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": limit}
        if start_ms is not None:
            params["startTime"] = start_ms
        if end_ms is not None:
            params["endTime"] = end_ms
        base = self.spot_base_url if market == "spot" else self.futures_base_url
        path = "/api/v3/klines" if market == "spot" else "/fapi/v1/klines"
        return self._get(base, path, params)

    def get_klines_parallel(
        self,
        requests: list[tuple[str, str, str, int]],
    ) -> list[list[list[Any]]]:
        """并行拉取多组 K 线，共享一次 throttle。"""
        if not requests:
            return []
        if len(requests) == 1:
            sym, interval, market, limit = requests[0]
            return [self.get_klines(sym, interval, market=market, limit=limit)]

        from concurrent.futures import ThreadPoolExecutor

        self._throttle()

        def _fetch(req: tuple[str, str, str, int]) -> list[list[Any]]:
            sym, interval, market, limit = req
            params: dict[str, Any] = {"symbol": sym, "interval": interval, "limit": limit}
            base = self.spot_base_url if market == "spot" else self.futures_base_url
            path = "/api/v3/klines" if market == "spot" else "/fapi/v1/klines"
            return self._get_no_throttle(base, path, params)

        with ThreadPoolExecutor(max_workers=min(len(requests), 4)) as pool:
            return list(pool.map(_fetch, requests))

    def get_spot_price(self, symbol: str) -> float:
        data = self._get(self.spot_base_url, "/api/v3/ticker/price", {"symbol": symbol})
        return float(data["price"])

    def get_spot_ticker_24hr(self, symbol: str) -> dict[str, Any]:
        data = self._get(self.spot_base_url, "/api/v3/ticker/24hr", {"symbol": symbol})
        return data if isinstance(data, dict) else data[0]

    def get_spot_tickers_24hr(self, *, symbol_status: str | None = "TRADING") -> list[dict[str, Any]]:
        """Spot 全市场 24h ticker（单请求）。默认仅 TRADING，与币安涨幅榜一致。"""
        params: dict[str, Any] = {}
        if symbol_status:
            params["symbolStatus"] = symbol_status
        data = self._get(self.spot_base_url, "/api/v3/ticker/24hr", params or None)
        return data if isinstance(data, list) else [data]

    def get_futures_tickers_24hr(self) -> list[dict[str, Any]]:
        """USDT-M 全市场 24h ticker（单请求）。覆盖仅有合约、无现货的币。"""
        data = self._get(self.futures_base_url, "/fapi/v1/ticker/24hr", None)
        return data if isinstance(data, list) else [data]

    def get_futures_exchange_info(self) -> dict[str, Any]:
        """USDT-M exchangeInfo（含 TradFi 永续 contractType / underlyingType）。"""
        data = self._get(self.futures_base_url, "/fapi/v1/exchangeInfo", None)
        return data if isinstance(data, dict) else {}

    def get_spot_prices(self, symbols: list[str]) -> dict[str, float]:
        prices: dict[str, float] = {}
        for symbol in symbols:
            try:
                prices[symbol] = self.get_spot_price(symbol)
            except httpx.HTTPError:
                continue
        return prices

    def get_futures_price(self, symbol: str) -> float:
        """USDT-M 最新价（近似标记价）。"""
        data = self._get(self.futures_base_url, "/fapi/v1/ticker/price", {"symbol": symbol})
        return float(data["price"])

    def get_futures_mark_price(self, symbol: str) -> float:
        data = self.get_premium_index(symbol)
        return float(data["markPrice"])

    def get_premium_index(self, symbol: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
        params = {"symbol": symbol} if symbol else None
        data = self._get(self.futures_base_url, "/fapi/v1/premiumIndex", params)
        return data

    def get_funding_rate_history(
        self,
        symbol: str,
        *,
        limit: int = 2,
        start_ms: int | None = None,
        end_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"symbol": symbol, "limit": limit}
        if start_ms is not None:
            params["startTime"] = start_ms
        if end_ms is not None:
            params["endTime"] = end_ms
        data = self._get(self.futures_base_url, "/fapi/v1/fundingRate", params)
        return data if isinstance(data, list) else [data]

    def get_futures_prices(self, symbols: list[str]) -> dict[str, float]:
        prices: dict[str, float] = {}
        for symbol in symbols:
            try:
                prices[symbol] = self.get_futures_mark_price(symbol)
            except httpx.HTTPError:
                try:
                    prices[symbol] = self.get_futures_price(symbol)
                except httpx.HTTPError:
                    continue
        return prices

    def fetch_klines_range(
        self,
        symbol: str,
        interval: str,
        start: datetime,
        end: datetime,
        *,
        market: str = "spot",
        limit: int = 1500,
    ) -> list[list[Any]]:
        start_ms = int(start.replace(tzinfo=timezone.utc).timestamp() * 1000)
        end_ms = int(end.replace(tzinfo=timezone.utc).timestamp() * 1000)
        all_klines: list[list[Any]] = []
        cursor = start_ms
        while cursor < end_ms:
            batch = self.get_klines(
                symbol,
                interval,
                market=market,
                start_ms=cursor,
                end_ms=end_ms,
                limit=limit,
            )
            if not batch:
                break
            all_klines.extend(batch)
            last_open = int(batch[-1][0])
            last_close = int(batch[-1][6])
            if last_open <= cursor:
                break
            cursor = last_close + 1
            if last_close >= end_ms:
                break
        # dedupe by open time
        seen: set[int] = set()
        unique: list[list[Any]] = []
        for k in all_klines:
            ot = int(k[0])
            if ot not in seen:
                seen.add(ot)
                unique.append(k)
        unique.sort(key=lambda x: int(x[0]))
        return unique
