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
                try:
                    ct_val = float(row.get("ctVal") or 1)
                except (TypeError, ValueError):
                    ct_val = 1.0
                try:
                    min_size = float(row.get("minSz") or 0)
                except (TypeError, ValueError):
                    min_size = 0.0
                try:
                    size_step = float(row.get("lotSz") or 0)
                except (TypeError, ValueError):
                    size_step = 0.0
                out[base] = Instrument(
                    exchange=self.exchange_id,
                    market=market,
                    base=base,
                    native_symbol=inst_id,
                    ct_val=ct_val if ct_val > 0 else 1.0,
                    min_size=min_size,
                    size_step=size_step,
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

    def _request(self, method: str, path: str, *, body_obj: dict[str, Any] | None = None) -> dict:
        body = json.dumps(body_obj) if body_obj is not None else ""
        with httpx.Client(timeout=self.timeout) as c:
            if method.upper() == "GET":
                resp = c.get(
                    f"{self.base_url}{path}",
                    headers=self._headers("GET", path, ""),
                )
            else:
                resp = c.post(
                    f"{self.base_url}{path}",
                    content=body,
                    headers=self._headers(method.upper(), path, body),
                )
            data = resp.json()
        if str(data.get("code")) != "0":
            raise RuntimeError(f"OKX API {path} failed: {data}")
        return data

    def get_spot_fills_history(
        self,
        *,
        limit: int = 100,
        after: str | None = None,
        inst_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """GET /api/v5/trade/fills-history?instType=SPOT（签名 path 含 query）。"""
        q = [f"instType=SPOT", f"limit={max(1, min(int(limit), 100))}"]
        if after:
            q.append(f"after={after}")
        if inst_id:
            q.append(f"instId={inst_id}")
        path = "/api/v5/trade/fills-history?" + "&".join(q)
        data = self._request("GET", path)
        rows = data.get("data") or []
        return [r for r in rows if isinstance(r, dict)]

    def place_market_buy(self, *, market: MarketKind, base: str, quote_usdt: float) -> dict:
        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"OKX no instrument {market.value} {base}")
        if quote_usdt <= 0:
            raise ValueError("quote_usdt must be > 0")
        if market != MarketKind.SPOT:
            raise NotImplementedError("use place_futures_market_open for OKX swap")
        body_obj: dict[str, Any] = {
            "instId": inst.native_symbol,
            "tdMode": "cash",
            "side": "buy",
            "ordType": "market",
            "tgtCcy": "quote_ccy",
            "sz": str(round(quote_usdt, 4)),
        }
        data = self._request("POST", "/api/v5/trade/order", body_obj=body_obj)
        # 尽量补 fill，供本地流水 / 成本回退使用
        row = (data.get("data") or [{}])[0] if isinstance(data.get("data"), list) else {}
        oid = str(row.get("ordId") or "")
        fill: dict[str, Any] = {
            "order_id": oid,
            "status": "submitted",
            "quantity": 0.0,
            "price": 0.0,
            "cost_usdt": float(quote_usdt),
            "raw": row,
        }
        if oid:
            try:
                fills = self.get_spot_fills_history(limit=20, inst_id=inst.native_symbol)
                matched = [f for f in fills if str(f.get("ordId") or "") == oid]
                if matched:
                    qty = sum(float(f.get("fillSz") or 0) for f in matched)
                    notional = sum(
                        float(f.get("fillPx") or 0) * float(f.get("fillSz") or 0)
                        for f in matched
                    )
                    px = (notional / qty) if qty > 0 else 0.0
                    fill.update(
                        {
                            "status": "filled",
                            "quantity": qty,
                            "price": px,
                            "cost_usdt": notional if notional > 0 else float(quote_usdt),
                        }
                    )
            except Exception as exc:
                logger.info("OKX spot fill confirm %s: %s", base.upper(), exc)
        return {**data, "fill": fill}

    def place_market_sell(
        self,
        *,
        market: MarketKind,
        base: str,
        quantity: float,
    ) -> dict:
        """现货市价卖出（sz=base 数量）。"""
        from decimal import Decimal, ROUND_DOWN

        inst = self.market._ensure_cache(market).get(base.upper())
        if not inst:
            raise ValueError(f"OKX no instrument {market.value} {base}")
        if market != MarketKind.SPOT:
            raise NotImplementedError("OKX futures close not wired here")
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
            raise ValueError(f"OKX sell qty {d} < minSz {min_sz} for {base}")
        sz = format(d, "f").rstrip("0").rstrip(".") or "0"
        if float(sz) <= 0:
            raise ValueError(f"OKX sell qty rounded to 0 for {base}")
        body_obj: dict[str, Any] = {
            "instId": inst.native_symbol,
            "tdMode": "cash",
            "side": "sell",
            "ordType": "market",
            "sz": sz,
        }
        data = self._request("POST", "/api/v5/trade/order", body_obj=body_obj)
        row = (data.get("data") or [{}])[0] if isinstance(data.get("data"), list) else {}
        oid = str(row.get("ordId") or "")
        fill: dict[str, Any] = {
            "order_id": oid,
            "status": "submitted",
            "quantity": float(sz),
            "price": 0.0,
            "cost_usdt": 0.0,
            "raw": row,
        }
        if oid:
            try:
                fills = self.get_spot_fills_history(limit=20, inst_id=inst.native_symbol)
                matched = [f for f in fills if str(f.get("ordId") or "") == oid]
                if matched:
                    fqty = sum(float(f.get("fillSz") or 0) for f in matched)
                    notional = sum(
                        float(f.get("fillPx") or 0) * float(f.get("fillSz") or 0)
                        for f in matched
                    )
                    px = (notional / fqty) if fqty > 0 else 0.0
                    fill.update(
                        {
                            "status": "filled",
                            "quantity": fqty if fqty > 0 else float(sz),
                            "price": px,
                            "cost_usdt": notional,
                        }
                    )
            except Exception as exc:
                logger.info("OKX spot sell fill confirm %s: %s", base.upper(), exc)
        return {**data, "fill": fill}

    def place_futures_market_open(
        self,
        *,
        base: str,
        side: str,
        margin_usdt: float,
        leverage: int = 5,
        price: float = 0.0,
    ) -> dict:
        """USDT 永续市价开仓（双向持仓 posSide）。"""
        base_u = base.upper()
        inst = self.market._ensure_cache(MarketKind.USDT_M).get(base_u)
        if not inst:
            raise ValueError(f"OKX no swap instrument {base_u}")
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
            raise RuntimeError(f"OKX no futures price for {base_u}")
        ct = float(inst.ct_val or 1.0) or 1.0
        notional = float(margin_usdt) * max(1, int(leverage))
        raw_sz = notional / (ct * px)
        if inst.min_size and raw_sz < float(inst.min_size):
            raw_sz = float(inst.min_size)
        if inst.size_step and inst.size_step > 0:
            steps = max(1, int(raw_sz / inst.size_step))
            raw_sz = steps * float(inst.size_step)
        if raw_sz <= 0:
            raise RuntimeError(f"OKX futures size too small for {base_u}")
        try:
            self._request(
                "POST",
                "/api/v5/account/set-leverage",
                body_obj={
                    "instId": inst.native_symbol,
                    "lever": str(int(leverage)),
                    "mgnMode": "isolated",
                    "posSide": "long" if side_u == "LONG" else "short",
                },
            )
        except Exception as exc:
            logger.info("OKX set-leverage %s: %s", base_u, exc)
        body_obj = {
            "instId": inst.native_symbol,
            "tdMode": "isolated",
            "side": "buy" if side_u == "LONG" else "sell",
            "posSide": "long" if side_u == "LONG" else "short",
            "ordType": "market",
            "sz": f"{raw_sz:.8f}".rstrip("0").rstrip("."),
        }
        data = self._request("POST", "/api/v5/trade/order", body_obj=body_obj)
        # 简化：OKX 市价通常即时成交；用回执 + 估算 fill
        row = (data.get("data") or [{}])[0] if isinstance(data.get("data"), list) else {}
        oid = str(row.get("ordId") or "")
        fill = {
            "order_id": oid,
            "status": "filled",
            "quantity": float(raw_sz) * ct,
            "price": px,
            "cost_usdt": float(raw_sz) * ct * px,
            "raw": row,
        }
        return {**data, "fill": fill}

    def list_futures_positions(self) -> list[dict[str, Any]]:
        """GET /api/v5/account/positions?instType=SWAP → 归一化持仓。"""
        data = self._request("GET", "/api/v5/account/positions?instType=SWAP")
        rows = data.get("data") or []
        out: list[dict[str, Any]] = []
        cache = self.market._ensure_cache(MarketKind.USDT_M)
        by_native = {inst.native_symbol: inst for inst in cache.values()}
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                pos_contracts = abs(float(row.get("pos") or 0))
            except (TypeError, ValueError):
                continue
            if pos_contracts <= 0:
                continue
            inst_id = str(row.get("instId") or "")
            inst = by_native.get(inst_id)
            base = inst.base if inst else inst_id.replace("-USDT-SWAP", "").replace("-SWAP", "")
            if not base:
                continue
            ct = float((inst.ct_val if inst else 0) or row.get("ctVal") or 1.0) or 1.0
            pos_side = str(row.get("posSide") or "net").lower()
            # net 模式用 pos 符号推断
            if pos_side in ("", "net"):
                try:
                    raw_pos = float(row.get("pos") or 0)
                except (TypeError, ValueError):
                    raw_pos = 0.0
                side_u = "LONG" if raw_pos > 0 else "SHORT"
            elif pos_side == "long":
                side_u = "LONG"
            elif pos_side == "short":
                side_u = "SHORT"
            else:
                continue
            try:
                entry = float(row.get("avgPx") or 0)
            except (TypeError, ValueError):
                entry = 0.0
            try:
                mark = float(row.get("markPx") or 0)
            except (TypeError, ValueError):
                mark = 0.0
            mgn = str(row.get("mgnMode") or "isolated").lower() or "isolated"
            c_time = row.get("cTime") or row.get("uTime") or ""
            entry_time = ""
            if c_time:
                try:
                    ms = int(float(c_time))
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
                    "quantity": pos_contracts * ct,
                    "close_size": pos_contracts,
                    "mgn_mode": mgn,
                    "entry_time": entry_time,
                    "native_symbol": inst_id,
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
        """USDT 永续市价平仓（双向：close long=sell+posSide long）。size=张数。"""
        from decimal import Decimal, ROUND_DOWN

        base_u = base.upper()
        inst = self.market._ensure_cache(MarketKind.USDT_M).get(base_u)
        if not inst:
            raise ValueError(f"OKX no swap instrument {base_u}")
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
            raise ValueError(f"OKX close sz {d} < minSz {min_sz} for {base_u}")
        if d <= 0:
            raise ValueError(f"OKX close sz rounded to 0 for {base_u}")
        td = str(mgn_mode or "isolated").lower()
        if td not in ("isolated", "cross"):
            td = "isolated"
        body_obj = {
            "instId": inst.native_symbol,
            "tdMode": td,
            "side": "sell" if side_u == "LONG" else "buy",
            "posSide": "long" if side_u == "LONG" else "short",
            "ordType": "market",
            "sz": format(d, "f").rstrip("0").rstrip(".") or "0",
        }
        data = self._request("POST", "/api/v5/trade/order", body_obj=body_obj)
        row = (data.get("data") or [{}])[0] if isinstance(data.get("data"), list) else {}
        oid = str(row.get("ordId") or "")
        ct = float(inst.ct_val or 1.0) or 1.0
        px = 0.0
        q = self.market.get_quote(MarketKind.USDT_M, base_u)
        if q:
            px = float(q.last or 0)
        fill = {
            "order_id": oid,
            "status": "submitted" if oid else "unknown",
            "quantity": float(d) * ct,
            "price": px,
            "cost_usdt": float(d) * ct * px if px > 0 else 0.0,
            "raw": row,
        }
        return {**data, "fill": fill}
