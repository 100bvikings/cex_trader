"""币安 HMAC 签名 REST（Spot / USDT-M），支持 demo / live base URL。"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Any
from urllib.parse import urlencode

import httpx

logger = logging.getLogger(__name__)


class BinanceSignedClient:
    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        base_url: str,
        request_delay: float = 0.05,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.base_url = base_url.rstrip("/")
        self.request_delay = request_delay
        self._last_request = 0.0
        self._client = httpx.Client(timeout=30.0)

    def close(self) -> None:
        self._client.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.request_delay:
            time.sleep(self.request_delay - elapsed)
        self._last_request = time.monotonic()

    def _sign(self, params: dict[str, Any]) -> str:
        query = urlencode(params, doseq=True)
        return hmac.new(
            self.api_secret.encode(), query.encode(), hashlib.sha256
        ).hexdigest()

    def request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        signed: bool = False,
    ) -> Any:
        if not self.api_key or not self.api_secret:
            raise RuntimeError("Missing Binance API credentials")
        self._throttle()
        params = dict(params or {})
        headers = {"X-MBX-APIKEY": self.api_key}
        if signed:
            params.setdefault("timestamp", int(time.time() * 1000))
            params["signature"] = self._sign(params)
        url = f"{self.base_url}{path}"
        resp = self._client.request(method, url, params=params, headers=headers)
        if resp.status_code >= 400:
            body = (resp.text or "")[:400]
            logger.warning(
                "Binance API %s %s -> %s %s",
                method,
                path,
                resp.status_code,
                body,
            )
            # 把交易所正文带进异常，便于上层判断 -4046 等可忽略错误
            raise httpx.HTTPStatusError(
                f"{resp.status_code} {resp.reason_phrase}: {body}",
                request=resp.request,
                response=resp,
            )
        if not resp.content:
            return {}
        return resp.json()


def demo_spot_base_url() -> str:
    import os

    return (
        os.environ.get("BINANCE_DEMO_SPOT_BASE_URL", "").strip()
        or "https://demo-api.binance.com"
    )


def demo_futures_base_url() -> str:
    import os

    return (
        os.environ.get("BINANCE_DEMO_FUTURES_BASE_URL", "").strip()
        or "https://demo-fapi.binance.com"
    )


def resolve_demo_credentials() -> tuple[str, str]:
    import os

    key = (
        os.environ.get("BINANCE_DEMO_API_KEY", "").strip()
        or os.environ.get("BINANCE_API_KEY", "").strip()
    )
    secret = (
        os.environ.get("BINANCE_DEMO_API_SECRET", "").strip()
        or os.environ.get("BINANCE_API_SECRET", "").strip()
    )
    return key, secret
