"""实盘 USDT-M 执行器骨架 — 默认关闭，需 LIVE_TRADING_CONFIRM + usdt_m_enabled。"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from typing import Any
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)


class LiveFuturesExecutor:
    """fapi 下单骨架：杠杆 / 保证金模式 / 市价开平。未启用时所有写操作拒绝。"""

    mode = "live_futures"
    market = "usdt_m"

    def __init__(self, config: dict[str, Any]) -> None:
        self.reload_config(config)

    def reload_config(self, config: dict[str, Any]) -> None:
        live = config.get("trading", {}).get("live", {})
        self.enabled = bool(live.get("enabled", False) and live.get("usdt_m_enabled", False))
        confirm = str(live.get("require_env_confirm") or "")
        if self.enabled and confirm:
            key, _, expect = confirm.partition("=")
            if os.environ.get(key) != expect:
                logger.warning("Live futures disabled: missing env confirm %s", confirm)
                self.enabled = False
        self.api_key = str(live.get("api_key") or os.environ.get("BINANCE_API_KEY") or "")
        self.api_secret = str(live.get("api_secret") or os.environ.get("BINANCE_API_SECRET") or "")
        bcfg = config.get("binance", {})
        self.base_url = str(bcfg.get("futures_base_url") or "https://fapi.binance.com").rstrip("/")
        self.default_leverage = int(
            config.get("trading", {}).get("futures_paper", {}).get("default_leverage", 5)
        )
        self.margin_type = str(
            config.get("trading", {}).get("futures_paper", {}).get("margin_type", "ISOLATED")
        ).upper()

    def _require_enabled(self) -> None:
        if not self.enabled:
            raise RuntimeError("Live USDT-M trading is disabled")
        if not self.api_key or not self.api_secret:
            raise RuntimeError("Missing Binance futures API credentials")

    def _sign(self, params: dict[str, Any]) -> str:
        query = urlencode(params, doseq=True)
        return hmac.new(
            self.api_secret.encode(), query.encode(), hashlib.sha256
        ).hexdigest()

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        signed: bool = False,
    ) -> Any:
        self._require_enabled()
        params = dict(params or {})
        headers = {"X-MBX-APIKEY": self.api_key}
        if signed:
            params["timestamp"] = int(time.time() * 1000)
            params["signature"] = self._sign(params)
        url = f"{self.base_url}{path}"
        with httpx.Client(timeout=30.0) as client:
            resp = client.request(method, url, params=params, headers=headers)
            resp.raise_for_status()
            return resp.json()

    def set_leverage(self, symbol: str, leverage: int | None = None) -> dict[str, Any]:
        lev = int(leverage or self.default_leverage)
        return self._request(
            "POST",
            "/fapi/v1/leverage",
            {"symbol": symbol.upper(), "leverage": lev},
            signed=True,
        )

    def set_margin_type(self, symbol: str, margin_type: str | None = None) -> dict[str, Any]:
        mt = (margin_type or self.margin_type).upper()
        try:
            return self._request(
                "POST",
                "/fapi/v1/marginType",
                {"symbol": symbol.upper(), "marginType": mt},
                signed=True,
            )
        except httpx.HTTPStatusError as exc:
            # -4046 already set
            if exc.response is not None and "No need to change" in exc.response.text:
                return {"msg": "unchanged", "marginType": mt}
            raise

    def place_market_order(
        self,
        *,
        symbol: str,
        side: str,
        position_side: str,
        quantity: float,
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        """side=BUY/SELL；position_side=LONG/SHORT（Hedge Mode）。"""
        params: dict[str, Any] = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": "MARKET",
            "quantity": quantity,
            "positionSide": position_side.upper(),
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        logger.info(
            "Live futures MARKET %s %s %s qty=%s reduce=%s",
            params["symbol"],
            params["side"],
            params["positionSide"],
            quantity,
            reduce_only,
        )
        return self._request("POST", "/fapi/v1/order", params, signed=True)

    def open_long(self, symbol: str, quantity: float, leverage: int | None = None) -> dict[str, Any]:
        self.set_margin_type(symbol)
        self.set_leverage(symbol, leverage)
        return self.place_market_order(
            symbol=symbol, side="BUY", position_side="LONG", quantity=quantity
        )

    def open_short(self, symbol: str, quantity: float, leverage: int | None = None) -> dict[str, Any]:
        self.set_margin_type(symbol)
        self.set_leverage(symbol, leverage)
        return self.place_market_order(
            symbol=symbol, side="SELL", position_side="SHORT", quantity=quantity
        )

    def close_long(self, symbol: str, quantity: float) -> dict[str, Any]:
        return self.place_market_order(
            symbol=symbol,
            side="SELL",
            position_side="LONG",
            quantity=quantity,
            reduce_only=True,
        )

    def close_short(self, symbol: str, quantity: float) -> dict[str, Any]:
        return self.place_market_order(
            symbol=symbol,
            side="BUY",
            position_side="SHORT",
            quantity=quantity,
            reduce_only=True,
        )
