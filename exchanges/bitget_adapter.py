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
from urllib.parse import urlencode

import httpx

from exchanges.types import ExchangeId, Instrument, MarketKind, Quote

logger = logging.getLogger(__name__)

_FILLED = frozenset({"filled", "partially_filled"})
_PENDING = frozenset({"live", "new", "sent", "init", "pending", "partial_fill"})
_CANCELLED = frozenset({"cancelled", "canceled"})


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


def _data_row(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not payload:
        return {}
    data = payload.get("data")
    if isinstance(data, list) and data:
        return data[0] if isinstance(data[0], dict) else {}
    if isinstance(data, dict):
        return data
    return {}


def parse_bitget_spot_fill(order_row: dict[str, Any]) -> dict[str, Any]:
    """从 orderInfo 行解析成交；未成交 quantity=0。"""
    status = str(order_row.get("status") or "").lower()
    qty = float(
        order_row.get("baseVolume")
        or order_row.get("fillQuantity")
        or order_row.get("baseQty")
        or 0
    )
    cost = float(
        order_row.get("quoteVolume")
        or order_row.get("fillTotalAmount")
        or order_row.get("quoteQty")
        or 0
    )
    px = float(order_row.get("priceAvg") or order_row.get("fillPrice") or 0)
    if px <= 0 and qty > 0 and cost > 0:
        px = cost / qty
    if cost <= 0 and px > 0 and qty > 0:
        cost = px * qty
    return {
        "order_id": str(order_row.get("orderId") or order_row.get("order_id") or ""),
        "status": status,
        "quantity": qty,
        "price": px,
        "cost_usdt": cost,
        "raw": order_row,
    }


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

    def _request(
        self,
        method: str,
        path: str,
        *,
        body_obj: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body = json.dumps(body_obj) if body_obj is not None else ""
        sign_path = path
        url = f"{self.base_url}{path}"
        if params:
            qs = urlencode({k: v for k, v in params.items() if v is not None and v != ""})
            if qs:
                sign_path = f"{path}?{qs}"
                url = f"{self.base_url}{sign_path}"
        with httpx.Client(timeout=self.timeout) as c:
            if method.upper() == "GET":
                resp = c.get(url, headers=self._headers("GET", sign_path, ""))
            else:
                resp = c.request(
                    method.upper(),
                    url,
                    content=body.encode() if body else None,
                    headers=self._headers(method.upper(), sign_path, body),
                )
            data = resp.json()
        if str(data.get("code")) not in ("00000", "0"):
            raise RuntimeError(f"Bitget API {path} failed: {data}")
        return data

    def get_order_info(
        self, *, order_id: str | None = None, client_oid: str | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if order_id:
            params["orderId"] = order_id
        if client_oid:
            params["clientOid"] = client_oid
        if not params:
            raise ValueError("orderId or clientOid required")
        return self._request("GET", "/api/v2/spot/trade/orderInfo", params=params)

    def cancel_order(
        self,
        *,
        symbol: str,
        order_id: str | None = None,
        client_oid: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"symbol": symbol}
        if order_id:
            body["orderId"] = order_id
        if client_oid:
            body["clientOid"] = client_oid
        return self._request("POST", "/api/v2/spot/trade/cancel-order", body_obj=body)

    def wait_spot_fill(
        self,
        *,
        order_id: str,
        symbol: str,
        attempts: int = 10,
        sleep_s: float = 0.35,
    ) -> dict[str, Any]:
        """轮询 orderInfo；仅 filled/partially_filled 且有数量才算成交。

        Bitget 市价单的 force 无效，Demo 常停在 SENT/live；未成交会撤单并抛错，
        避免本地记「假买入」而总览（交易所余额）为空。
        """
        last_fill: dict[str, Any] = {
            "order_id": order_id,
            "status": "",
            "quantity": 0.0,
            "price": 0.0,
            "cost_usdt": 0.0,
            "raw": {},
        }
        for i in range(max(1, attempts)):
            info = self.get_order_info(order_id=order_id)
            row = _data_row(info)
            fill = parse_bitget_spot_fill(row)
            last_fill = fill
            status = fill["status"]
            qty = float(fill["quantity"] or 0)
            if status in _FILLED or qty > 0:
                if qty <= 0:
                    raise RuntimeError(f"Bitget order {order_id} {status} but qty=0: {row}")
                return fill
            if status in _CANCELLED:
                raise RuntimeError(f"Bitget order {order_id} cancelled unfilled: {row}")
            # 中途尝试撤销卡在 SENT/live 的单，避免幽灵挂单
            if status in _PENDING and i >= max(2, attempts // 2):
                try:
                    self.cancel_order(symbol=symbol, order_id=order_id)
                except Exception as exc:
                    logger.info("Bitget cancel %s: %s", order_id, exc)
            time.sleep(sleep_s)
        try:
            self.cancel_order(symbol=symbol, order_id=order_id)
        except Exception:
            pass
        raise RuntimeError(
            f"Bitget order {order_id} not filled "
            f"(status={last_fill.get('status') or 'unknown'}): {last_fill.get('raw')}"
        )

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        """现货市价买：size=USDT；下单后必须确认成交才返回。"""
        from exchanges.venue_exec import new_client_oid

        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"Bitget no instrument {market.value} {base}")
        if market != MarketKind.SPOT:
            raise NotImplementedError("Bitget futures market buy via adapter pending; use spot for now")
        if quote_usdt <= 0:
            raise ValueError("quote_usdt must be > 0")
        # force 对 market 无效（Bitget 文档）；勿依赖 ioc 防 SENT
        client_oid = new_client_oid("bg")
        body_obj = {
            "symbol": inst.native_symbol,
            "side": "buy",
            "orderType": "market",
            "size": f"{float(quote_usdt):.4f}".rstrip("0").rstrip(".")
            if float(quote_usdt) >= 1
            else f"{float(quote_usdt):.8f}".rstrip("0").rstrip("."),
            "clientOid": client_oid,
        }
        data = self._request("POST", "/api/v2/spot/trade/place-order", body_obj=body_obj)
        order_id = str(_data_row(data).get("orderId") or "")
        if not order_id:
            raise RuntimeError(f"Bitget place-order missing orderId: {data}")
        fill = self.wait_spot_fill(order_id=order_id, symbol=inst.native_symbol)
        return {
            **data,
            "fill": fill,
            "data": {
                **(_data_row(data)),
                "orderId": order_id,
                "clientOid": client_oid,
                "status": fill.get("status"),
                "priceAvg": fill.get("price"),
                "baseVolume": fill.get("quantity"),
                "quoteVolume": fill.get("cost_usdt"),
            },
        }
