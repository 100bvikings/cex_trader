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
                try:
                    min_size = float(row.get("minTradeAmount") or row.get("minTradeNum") or 0)
                except (TypeError, ValueError):
                    min_size = 0.0
                try:
                    qty_place = int(float(row.get("quantityPrecision") or row.get("volumePlace") or 0))
                    step = (10 ** (-qty_place)) if qty_place > 0 else 0.0
                except (TypeError, ValueError):
                    step = 0.0
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=MarketKind.SPOT,
                    base=base,
                    native_symbol=sym,
                    min_size=min_size,
                    size_step=step,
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
                try:
                    ct_val = float(row.get("sizeMultiplier") or row.get("ctVal") or 1)
                except (TypeError, ValueError):
                    ct_val = 1.0
                try:
                    min_size = float(row.get("minTradeNum") or 0)
                except (TypeError, ValueError):
                    min_size = 0.0
                try:
                    vol_place = int(float(row.get("volumePlace") or 0))
                    step = (10 ** (-vol_place)) if vol_place > 0 else 0.0
                except (TypeError, ValueError):
                    step = 0.0
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=MarketKind.USDT_M,
                    base=base,
                    native_symbol=sym,
                    ct_val=ct_val if ct_val > 0 else 1.0,
                    min_size=min_size,
                    size_step=step,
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

    @staticmethod
    def _fmt_size(x: float, *, places: int = 6) -> str:
        s = f"{float(x):.{places}f}".rstrip("0").rstrip(".")
        return s or "0"

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        """现货买入：用限价 IOC（ask*1.005）——Bitget 市价单 force 无效，Demo 易停 SENT。"""
        from exchanges.venue_exec import new_client_oid

        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"Bitget no instrument {market.value} {base}")
        if market != MarketKind.SPOT:
            raise NotImplementedError("use place_futures_market_open for Bitget USDT-M")
        if quote_usdt <= 0:
            raise ValueError("quote_usdt must be > 0")
        q = self.market.get_quote(MarketKind.SPOT, base.upper())
        ask = float(q.buy_price) if q else 0.0
        if ask <= 0:
            raise RuntimeError(f"Bitget no ask for {base}")
        limit_px = ask * 1.005
        base_qty = float(quote_usdt) / limit_px
        client_oid = new_client_oid("bg")
        body_obj = {
            "symbol": inst.native_symbol,
            "side": "buy",
            "orderType": "limit",
            "force": "ioc",
            "price": self._fmt_size(limit_px, places=8),
            "size": self._fmt_size(base_qty, places=8),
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

    def place_market_sell(
        self,
        *,
        market: MarketKind,
        base: str,
        quantity: float,
    ) -> dict:
        """现货卖出：限价 IOC（bid*0.995），与买入同样规避 Demo 市价 SENT。"""
        from decimal import Decimal, ROUND_DOWN

        from exchanges.venue_exec import new_client_oid

        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"Bitget no instrument {market.value} {base}")
        if market != MarketKind.SPOT:
            raise NotImplementedError("Bitget futures close not wired here")
        qty = float(quantity or 0)
        if qty <= 0:
            raise ValueError("quantity must be > 0")
        step = float(inst.size_step or 0) or 0.0
        min_sz = float(inst.min_size or 0) or 0.0
        d = Decimal(str(qty))
        if step > 0:
            s = Decimal(str(step))
            d = (d / s).to_integral_value(rounding=ROUND_DOWN) * s
        if min_sz > 0 and d < Decimal(str(min_sz)):
            raise ValueError(f"Bitget sell qty {d} < minTradeAmount {min_sz} for {base}")
        if d <= 0:
            raise ValueError(f"Bitget sell qty rounded to 0 for {base}")
        q = self.market.get_quote(MarketKind.SPOT, base.upper())
        bid = float(q.sell_price) if q else 0.0
        if bid <= 0:
            raise RuntimeError(f"Bitget no bid for {base}")
        limit_px = bid * 0.995
        client_oid = new_client_oid("bgs")
        body_obj = {
            "symbol": inst.native_symbol,
            "side": "sell",
            "orderType": "limit",
            "force": "ioc",
            "price": self._fmt_size(limit_px, places=8),
            "size": self._fmt_size(float(d), places=8),
            "clientOid": client_oid,
        }
        data = self._request("POST", "/api/v2/spot/trade/place-order", body_obj=body_obj)
        order_id = str(_data_row(data).get("orderId") or "")
        if not order_id:
            raise RuntimeError(f"Bitget sell place-order missing orderId: {data}")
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

    def place_futures_market_open(
        self,
        *,
        base: str,
        side: str,
        margin_usdt: float,
        leverage: int = 5,
        price: float = 0.0,
    ) -> dict:
        """USDT 永续市价开仓（hedge：tradeSide=open）。确认成交后返回 fill。"""
        from exchanges.venue_exec import new_client_oid

        base_u = base.upper()
        inst = self.market._ensure_cache(MarketKind.USDT_M).get(base_u)
        if not inst:
            raise ValueError(f"Bitget no futures instrument {base_u}")
        if margin_usdt <= 0:
            raise ValueError("margin_usdt must be > 0")
        side_u = str(side).upper()
        if side_u not in ("LONG", "SHORT"):
            raise ValueError("side must be LONG or SHORT")
        px = float(price or 0)
        if px <= 0:
            q = self.market.get_quote(MarketKind.USDT_M, base_u)
            px = float(q.last if q else 0)
        if px <= 0:
            raise RuntimeError(f"Bitget no futures price for {base_u}")
        ct = float(inst.ct_val or 1.0) or 1.0
        notional = float(margin_usdt) * max(1, int(leverage))
        # size = 张数；1 张 ≈ ct_val 标的
        raw_size = notional / px / ct
        if inst.min_size and raw_size < float(inst.min_size):
            raw_size = float(inst.min_size)
        if inst.size_step and inst.size_step > 0:
            steps = max(1, int(raw_size / inst.size_step))
            raw_size = steps * float(inst.size_step)
        if raw_size <= 0:
            raise RuntimeError(f"Bitget futures size too small for {base_u}")
        # 设置杠杆（失败不阻断，部分账户已设）
        try:
            self._request(
                "POST",
                "/api/v2/mix/account/set-leverage",
                body_obj={
                    "symbol": inst.native_symbol,
                    "productType": "USDT-FUTURES",
                    "marginCoin": "USDT",
                    "leverage": str(int(leverage)),
                    "holdSide": "long" if side_u == "LONG" else "short",
                },
            )
        except Exception as exc:
            logger.info("Bitget set-leverage %s: %s", base_u, exc)
        client_oid = new_client_oid("bgf")
        body_obj = {
            "symbol": inst.native_symbol,
            "productType": "USDT-FUTURES",
            "marginMode": "isolated",
            "marginCoin": "USDT",
            "size": self._fmt_size(raw_size, places=8),
            "side": "buy" if side_u == "LONG" else "sell",
            "tradeSide": "open",
            "orderType": "market",
            "clientOid": client_oid,
        }
        data = self._request("POST", "/api/v2/mix/order/place-order", body_obj=body_obj)
        order_id = str(_data_row(data).get("orderId") or "")
        if not order_id:
            raise RuntimeError(f"Bitget futures place missing orderId: {data}")
        # 复用 spot orderInfo 路径不适用；查 mix 订单
        fill = self.wait_futures_fill(order_id=order_id, symbol=inst.native_symbol)
        return {**data, "fill": fill, "data": {**_data_row(data), "orderId": order_id}}

    def get_futures_order_info(self, *, order_id: str, symbol: str) -> dict[str, Any]:
        return self._request(
            "GET",
            "/api/v2/mix/order/detail",
            params={
                "symbol": symbol,
                "productType": "USDT-FUTURES",
                "orderId": order_id,
            },
        )

    def wait_futures_fill(
        self,
        *,
        order_id: str,
        symbol: str,
        attempts: int = 10,
        sleep_s: float = 0.35,
    ) -> dict[str, Any]:
        last: dict[str, Any] = {
            "order_id": order_id,
            "status": "",
            "quantity": 0.0,
            "price": 0.0,
            "cost_usdt": 0.0,
            "raw": {},
        }
        for _ in range(max(1, attempts)):
            info = self.get_futures_order_info(order_id=order_id, symbol=symbol)
            row = _data_row(info)
            # mix detail 字段：baseVolume / priceAvg / status / size / quoteVolume
            status = str(row.get("status") or row.get("state") or "").lower()
            qty = float(row.get("baseVolume") or row.get("filledQty") or row.get("size") or 0)
            # 若 size 是张数且已成交，用 filled 优先
            filled = float(row.get("baseVolume") or row.get("filledQty") or 0)
            if filled > 0:
                qty = filled
            px = float(row.get("priceAvg") or row.get("fillPrice") or 0)
            cost = float(row.get("quoteVolume") or 0)
            if cost <= 0 and px > 0 and qty > 0:
                cost = px * qty
            last = {
                "order_id": order_id,
                "status": status,
                "quantity": qty,
                "price": px,
                "cost_usdt": cost,
                "raw": row,
            }
            if status in _FILLED or (qty > 0 and status not in _PENDING):
                if qty <= 0:
                    raise RuntimeError(f"Bitget futures {order_id} {status} qty=0: {row}")
                return last
            if status in _CANCELLED:
                raise RuntimeError(f"Bitget futures cancelled: {row}")
            time.sleep(sleep_s)
        raise RuntimeError(
            f"Bitget futures not filled (status={last.get('status')}): {last.get('raw')}"
        )

    def list_futures_positions(self) -> list[dict[str, Any]]:
        """GET /api/v2/mix/position/all-position → 归一化持仓。"""
        data = self._request(
            "GET",
            "/api/v2/mix/position/all-position",
            params={"productType": "USDT-FUTURES", "marginCoin": "USDT"},
        )
        rows = data.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("list") or rows.get("positions") or []
        out: list[dict[str, Any]] = []
        cache = self.market._ensure_cache(MarketKind.USDT_M)
        by_native = {inst.native_symbol: inst for inst in cache.values()}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            try:
                total = abs(float(row.get("available") or row.get("total") or row.get("size") or 0))
            except (TypeError, ValueError):
                continue
            if total <= 0:
                continue
            sym = str(row.get("symbol") or "")
            inst = by_native.get(sym)
            base = inst.base if inst else (
                sym[:-4] if sym.upper().endswith("USDT") else sym
            )
            if not base:
                continue
            hold = str(row.get("holdSide") or row.get("side") or "").lower()
            if hold in ("long", "buy"):
                side_u = "LONG"
            elif hold in ("short", "sell"):
                side_u = "SHORT"
            else:
                continue
            try:
                entry = float(row.get("openPriceAvg") or row.get("averageOpenPrice") or 0)
            except (TypeError, ValueError):
                entry = 0.0
            try:
                mark = float(row.get("markPrice") or row.get("marketPrice") or 0)
            except (TypeError, ValueError):
                mark = 0.0
            mgn = str(row.get("marginMode") or "isolated").lower() or "isolated"
            if mgn in ("crossed",):
                mgn = "cross"
            c_time = row.get("cTime") or row.get("uTime") or ""
            entry_time = ""
            if c_time:
                try:
                    ms = int(float(c_time))
                    from datetime import datetime, timezone

                    entry_time = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()
                except (TypeError, ValueError, OSError):
                    entry_time = ""
            out.append(
                {
                    "symbol": f"{base.upper()}USDT",
                    "base": base.upper(),
                    "position_side": side_u,
                    "entry_price": entry,
                    "mark_price": mark,
                    "quantity": total,
                    "close_size": total,
                    "mgn_mode": mgn if mgn in ("isolated", "cross") else "isolated",
                    "entry_time": entry_time,
                    "native_symbol": sym,
                    "raw": row,
                }
            )
        return out

    def place_futures_market_close(
        self,
        *,
        base: str,
        side: str,
        size: float,
        mgn_mode: str = "isolated",
    ) -> dict:
        """USDT 永续市价平仓。hedge：close long = buy + tradeSide=close；size=标的数量。"""
        from decimal import Decimal, ROUND_DOWN

        from exchanges.venue_exec import new_client_oid

        base_u = base.upper()
        inst = self.market._ensure_cache(MarketKind.USDT_M).get(base_u)
        if not inst:
            raise ValueError(f"Bitget no futures instrument {base_u}")
        side_u = str(side).upper()
        if side_u not in ("LONG", "SHORT"):
            raise ValueError("side must be LONG or SHORT")
        qty = float(size or 0)
        if qty <= 0:
            raise ValueError("size must be > 0")
        step = float(inst.size_step or 0) or 0.0
        min_sz = float(inst.min_size or 0) or 0.0
        d = Decimal(str(qty))
        if step > 0:
            s = Decimal(str(step))
            d = (d / s).to_integral_value(rounding=ROUND_DOWN) * s
        if min_sz > 0 and d < Decimal(str(min_sz)):
            raise ValueError(f"Bitget close size {d} < min {min_sz} for {base_u}")
        if d <= 0:
            raise ValueError(f"Bitget close size rounded to 0 for {base_u}")
        td = str(mgn_mode or "isolated").lower()
        if td in ("crossed",):
            td = "cross"
        if td not in ("isolated", "cross"):
            td = "isolated"
        client_oid = new_client_oid("bgc")
        # Bitget hedge 平多：side=buy + tradeSide=close；平空：side=sell + close
        body_obj = {
            "symbol": inst.native_symbol,
            "productType": "USDT-FUTURES",
            "marginMode": td,
            "marginCoin": "USDT",
            "size": self._fmt_size(float(d), places=8),
            "side": "buy" if side_u == "LONG" else "sell",
            "tradeSide": "close",
            "orderType": "market",
            "clientOid": client_oid,
        }
        data = self._request("POST", "/api/v2/mix/order/place-order", body_obj=body_obj)
        order_id = str(_data_row(data).get("orderId") or "")
        if not order_id:
            raise RuntimeError(f"Bitget futures close missing orderId: {data}")
        fill = self.wait_futures_fill(order_id=order_id, symbol=inst.native_symbol)
        return {**data, "fill": fill, "data": {**_data_row(data), "orderId": order_id}}
