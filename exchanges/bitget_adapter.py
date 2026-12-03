"""Bitget 行情 + 可选模拟盘下单。

Demo：使用 Demo API Key，Header 加 `paptrading: 1`。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from exchanges.types import ExchangeId, Instrument, MarketKind, Quote

logger = logging.getLogger(__name__)


class BitgetMarketClient:
    exchange_id = ExchangeId.BITGET

    def __init__(
        self,
        *,
        base_url: str = "https://api.bitget.com",
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._spot_cache: dict[str, Instrument] | None = None
        self._fut_cache: dict[str, Instrument] | None = None

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.timeout)

    def list_instruments(self, market: MarketKind) -> list[Instrument]:
        return list(self._ensure_cache(market).values())

    def has_instrument(self, market: MarketKind, base: str) -> bool:
        return base.upper() in self._ensure_cache(market)

    def get_quote(self, market: MarketKind, base: str) -> Quote | None:
        base_u = base.upper()
        inst = self._ensure_cache(market).get(base_u)
        if not inst:
            return None
        try:
            with self._client() as c:
                if market == MarketKind.SPOT:
                    resp = c.get(
                        f"{self.base_url}/api/v2/spot/market/tickers",
                        params={"symbol": inst.native_symbol},
                    )
                    resp.raise_for_status()
                    rows = resp.json().get("data") or []
                    row = rows[0] if rows else {}
                    last = float(row.get("lastPr") or 0)
                    bid = float(row.get("bidPr") or 0)
                    ask = float(row.get("askPr") or 0)
                else:
                    resp = c.get(
                        f"{self.base_url}/api/v2/mix/market/ticker",
                        params={
                            "symbol": inst.native_symbol,
                            "productType": "USDT-FUTURES",
                        },
                    )
                    resp.raise_for_status()
                    rows = resp.json().get("data") or []
                    row = rows[0] if rows else {}
                    last = float(row.get("lastPr") or 0)
                    bid = float(row.get("bidPr") or 0)
                    ask = float(row.get("askPr") or 0)
            if last <= 0 and ask <= 0:
                return None
            return Quote(
                exchange=self.exchange_id,
                market=market,
                base=base_u,
                native_symbol=inst.native_symbol,
                last=last or ask or bid,
                bid=bid,
                ask=ask,
            )
        except Exception as exc:
            logger.info("Bitget quote failed %s %s: %s", market.value, base_u, exc)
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
            resp = c.get(f"{self.base_url}/api/v2/spot/public/symbols")
            resp.raise_for_status()
            for row in resp.json().get("data") or []:
                if str(row.get("status") or "").lower() not in ("online", "1", "true", ""):
                    # Bitget: status online
                    if row.get("status") != "online":
                        continue
                if str(row.get("quoteCoin") or "").upper() != "USDT":
                    continue
                base = str(row.get("baseCoin") or "").upper()
                sym = str(row.get("symbol") or "")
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
            resp = c.get(
                f"{self.base_url}/api/v2/mix/market/contracts",
                params={"productType": "USDT-FUTURES"},
            )
            resp.raise_for_status()
            for row in resp.json().get("data") or []:
                if str(row.get("symbolStatus") or row.get("status") or "normal") not in (
                    "normal",
                    "listed",
                    "online",
                    "",
                ):
                    continue
                base = str(row.get("baseCoin") or "").upper()
                sym = str(row.get("symbol") or "")
                if not base or not sym:
                    continue
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=MarketKind.USDT_M,
                    base=base,
                    native_symbol=sym,
                )
        return out


class BitgetTradingClient:
    exchange_id = ExchangeId.BITGET

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        passphrase: str,
        demo: bool = True,
        base_url: str = "https://api.bitget.com",
        timeout: float = 20.0,
        market_client: BitgetMarketClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.passphrase = passphrase
        self.demo = demo
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.market = market_client or BitgetMarketClient(base_url=base_url, timeout=timeout)

    def _sign(self, timestamp: str, method: str, path: str, body: str) -> str:
        msg = f"{timestamp}{method.upper()}{path}{body}"
        digest = hmac.new(self.api_secret.encode(), msg.encode(), hashlib.sha256).digest()
        return base64.b64encode(digest).decode()

    def _headers(self, method: str, path: str, body: str) -> dict[str, str]:
        ts = str(int(time.time() * 1000))
        headers = {
            "ACCESS-KEY": self.api_key,
            "ACCESS-SIGN": self._sign(ts, method, path, body),
            "ACCESS-TIMESTAMP": ts,
            "ACCESS-PASSPHRASE": self.passphrase,
            "Content-Type": "application/json",
            "locale": "en-US",
        }
        if self.demo:
            headers["paptrading"] = "1"
        return headers

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        """现货市价买：size 为报价币(USDT)金额；force=ioc 避免挂单停在 SENT。"""
        from exchanges.venue_exec import new_client_oid

        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"Bitget no instrument {market.value} {base}")
        if market != MarketKind.SPOT:
            raise NotImplementedError("Bitget futures market buy via adapter pending; use spot for now")
        if quote_usdt <= 0:
            raise ValueError("quote_usdt must be > 0")
        # Bitget v2: market buy 的 size = 花费的 quote 数量；市价单用 ioc
        body_obj = {
            "symbol": inst.native_symbol,
            "side": "buy",
            "orderType": "market",
            "force": "ioc",
            "size": f"{float(quote_usdt):.4f}".rstrip("0").rstrip(".")
            if float(quote_usdt) >= 1
            else f"{float(quote_usdt):.8f}".rstrip("0").rstrip("."),
            "clientOid": new_client_oid("bg"),
        }
        body = json.dumps(body_obj)
        path = "/api/v2/spot/trade/place-order"
        with httpx.Client(timeout=self.timeout) as c:
            resp = c.post(
                f"{self.base_url}{path}",
                content=body,
                headers=self._headers("POST", path, body),
            )
            data = resp.json()
            if str(data.get("code")) not in ("00000", "0"):
                raise RuntimeError(f"Bitget order failed: {data}")
            return data
