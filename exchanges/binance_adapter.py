"""Binance 行情适配（复用公开 REST）。"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from exchanges.types import ExchangeId, Instrument, MarketKind, Quote

logger = logging.getLogger(__name__)


class BinanceMarketClient:
    exchange_id = ExchangeId.BINANCE

    def __init__(
        self,
        *,
        spot_base_url: str = "https://api.binance.com",
        futures_base_url: str = "https://fapi.binance.com",
        timeout: float = 15.0,
    ) -> None:
        self.spot_base_url = spot_base_url.rstrip("/")
        self.futures_base_url = futures_base_url.rstrip("/")
        self.timeout = timeout
        self._spot_cache: dict[str, Instrument] | None = None
        self._fut_cache: dict[str, Instrument] | None = None

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.timeout)

    def list_instruments(self, market: MarketKind) -> list[Instrument]:
        cache = self._ensure_cache(market)
        return list(cache.values())

    def has_instrument(self, market: MarketKind, base: str) -> bool:
        return base.upper() in self._ensure_cache(market)

    def get_quote(self, market: MarketKind, base: str) -> Quote | None:
        base_u = base.upper()
        inst = self._ensure_cache(market).get(base_u)
        if not inst:
            return None
        sym = inst.native_symbol
        try:
            with self._client() as c:
                if market == MarketKind.SPOT:
                    data = c.get(
                        f"{self.spot_base_url}/api/v3/ticker/bookTicker",
                        params={"symbol": sym},
                    )
                    data.raise_for_status()
                    row = data.json()
                    bid = float(row.get("bidPrice") or 0)
                    ask = float(row.get("askPrice") or 0)
                    last = ask or bid
                else:
                    data = c.get(
                        f"{self.futures_base_url}/fapi/v1/ticker/bookTicker",
                        params={"symbol": sym},
                    )
                    data.raise_for_status()
                    row = data.json()
                    bid = float(row.get("bidPrice") or 0)
                    ask = float(row.get("askPrice") or 0)
                    last = ask or bid
            if last <= 0:
                return None
            return Quote(
                exchange=self.exchange_id,
                market=market,
                base=base_u,
                native_symbol=sym,
                last=last,
                bid=bid,
                ask=ask,
            )
        except Exception as exc:
            logger.info("Binance quote failed %s %s: %s", market.value, base_u, exc)
            return None

    def _ensure_cache(self, market: MarketKind) -> dict[str, Instrument]:
        if market == MarketKind.SPOT:
            if self._spot_cache is None:
                self._spot_cache = self._load_spot()
            return self._spot_cache
        if self._fut_cache is None:
            self._fut_cache = self._load_fut()
        return self._fut_cache

    def _load_spot(self) -> dict[str, Instrument]:
        out: dict[str, Instrument] = {}
        with self._client() as c:
            resp = c.get(f"{self.spot_base_url}/api/v3/exchangeInfo")
            resp.raise_for_status()
            for s in resp.json().get("symbols") or []:
                if s.get("status") != "TRADING" or s.get("quoteAsset") != "USDT":
                    continue
                base = str(s.get("baseAsset") or "").upper()
                sym = str(s.get("symbol") or "")
                if not base or not sym:
                    continue
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=MarketKind.SPOT,
                    base=base,
                    native_symbol=sym,
                )
        return out

    def _load_fut(self) -> dict[str, Instrument]:
        out: dict[str, Instrument] = {}
        with self._client() as c:
            resp = c.get(f"{self.futures_base_url}/fapi/v1/exchangeInfo")
            resp.raise_for_status()
            for s in resp.json().get("symbols") or []:
                if s.get("status") != "TRADING" or s.get("quoteAsset") != "USDT":
                    continue
                # 跳过交割合约（带下划线）
                sym = str(s.get("symbol") or "")
                if "_" in sym:
                    continue
                base = str(s.get("baseAsset") or "").upper()
                if not base or not sym:
                    continue
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=MarketKind.USDT_M,
                    base=base,
                    native_symbol=sym,
                )
        return out


class BinanceTradingClient:
    """占位：实盘/Demo 仍走现有 trading/live_*；多所路由先用行情层。"""

    exchange_id = ExchangeId.BINANCE

    def __init__(self, *, demo: bool = True, **_kwargs: Any) -> None:
        self.demo = demo

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        raise NotImplementedError("Binance live path remains in trading/live_*; use paper/live executors")
