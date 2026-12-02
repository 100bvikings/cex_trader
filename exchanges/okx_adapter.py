"""OKX 行情 + 可选模拟盘下单。

Demo：同一 REST 域名，Header 加 `x-simulated-trading: 1`，需 Demo Trading API Key。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from exchanges.types import ExchangeId, Instrument, MarketKind, Quote

logger = logging.getLogger(__name__)


class OkxMarketClient:
    exchange_id = ExchangeId.OKX

    def __init__(
        self,
        *,
        base_url: str = "https://www.okx.com",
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
                resp = c.get(
                    f"{self.base_url}/api/v5/market/ticker",
                    params={"instId": inst.native_symbol},
                )
                resp.raise_for_status()
                rows = resp.json().get("data") or []
                if not rows:
                    return None
                row = rows[0]
                last = float(row.get("last") or 0)
                bid = float(row.get("bidPx") or 0)
                ask = float(row.get("askPx") or 0)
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
            logger.info("OKX quote failed %s %s: %s", market.value, base_u, exc)
            return None

    def _ensure_cache(self, market: MarketKind) -> dict[str, Instrument]:
        if market == MarketKind.SPOT:
            if self._spot_cache is None:
                self._spot_cache = self._load("SPOT", MarketKind.SPOT)
            return self._spot_cache
        if self._fut_cache is None:
            self._fut_cache = self._load("SWAP", MarketKind.USDT_M)
        return self._fut_cache

    def _load(self, inst_type: str, market: MarketKind) -> dict[str, Instrument]:
        out: dict[str, Instrument] = {}
        with self._client() as c:
            resp = c.get(
                f"{self.base_url}/api/v5/public/instruments",
                params={"instType": inst_type},
            )
            resp.raise_for_status()
            for row in resp.json().get("data") or []:
                if row.get("state") and row.get("state") != "live":
                    continue
                inst_id = str(row.get("instId") or "")
                if market == MarketKind.USDT_M:
                    if not inst_id.endswith("-USDT-SWAP"):
                        continue
                    base = inst_id.split("-")[0].upper()
                else:
                    if str(row.get("quoteCcy") or "").upper() != "USDT":
                        continue
                    base = str(row.get("baseCcy") or "").upper()
                if not base or not inst_id:
                    continue
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=market,
                    base=base,
                    native_symbol=inst_id,
                )
        return out


class OkxTradingClient:
    exchange_id = ExchangeId.OKX

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        passphrase: str,
        demo: bool = True,
        base_url: str = "https://www.okx.com",
        timeout: float = 20.0,
        market_client: OkxMarketClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.passphrase = passphrase
        self.demo = demo
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.market = market_client or OkxMarketClient(base_url=base_url, timeout=timeout)

    def _sign(self, timestamp: str, method: str, path: str, body: str) -> str:
        prehash = f"{timestamp}{method.upper()}{path}{body}"
        digest = hmac.new(
            self.api_secret.encode(), prehash.encode(), hashlib.sha256
        ).digest()
        return base64.b64encode(digest).decode()

    def _headers(self, method: str, path: str, body: str) -> dict[str, str]:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        headers = {
            "OK-ACCESS-KEY": self.api_key,
            "OK-ACCESS-SIGN": self._sign(ts, method, path, body),
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self.passphrase,
            "Content-Type": "application/json",
        }
        if self.demo:
            headers["x-simulated-trading"] = "1"
        return headers

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"OKX no instrument {market.value} {base}")
        if quote_usdt <= 0:
            raise ValueError("quote_usdt must be > 0")
        body_obj: dict[str, Any] = {
            "instId": inst.native_symbol,
            "tdMode": "cash" if market == MarketKind.SPOT else "cross",
            "side": "buy",
            "ordType": "market",
        }
        if market == MarketKind.SPOT:
            body_obj["tgtCcy"] = "quote_ccy"
            body_obj["sz"] = str(round(quote_usdt, 4))
        else:
            # SWAP：用张数粗算（需 ctVal）；先用市价买约等值 — 简化为按 USDT 名义需交易所支持
            body_obj["side"] = "buy"
            body_obj["posSide"] = "long"
            # OKX market buy with sz in contracts is complex; use reduce-only free form via notional if available
            body_obj["sz"] = "1"
            body_obj["px"] = ""  # market
        body = json.dumps(body_obj)
        path = "/api/v5/trade/order"
        with httpx.Client(timeout=self.timeout) as c:
            resp = c.post(
                f"{self.base_url}{path}",
                content=body,
                headers=self._headers("POST", path, body),
            )
            data = resp.json()
            if str(data.get("code")) != "0":
                raise RuntimeError(f"OKX order failed: {data}")
            return data
