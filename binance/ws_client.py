"""Binance WebSocket（Spot + USDT-M）。"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Awaitable, Callable, Sequence

import websockets

logger = logging.getLogger(__name__)

TickerHandler = Callable[[dict[str, Any], str], Awaitable[None]]
StreamErrorHandler = Callable[[str], None]

# 部分地区（含常见 VPS）对 fstream.binance.com 能握手却永不推送；
# fstream.binancefuture.com 为可用镜像，作默认主地址。
DEFAULT_SPOT_URL = "wss://stream.binance.com:9443/ws/!miniTicker@arr"
DEFAULT_FUTURES_URL = "wss://fstream.binancefuture.com/ws/!ticker@arr"
DEFAULT_FUTURES_FALLBACKS = (
    "wss://fstream.binance.com/ws/!ticker@arr",
)


class SilentStreamError(RuntimeError):
    """已连接但在超时内未收到任何行情帧。"""


class BinanceWSClient:
    SPOT_URL = DEFAULT_SPOT_URL
    FUTURES_URL = DEFAULT_FUTURES_URL

    def __init__(
        self,
        on_ticker: TickerHandler,
        *,
        spot_enabled: bool = True,
        futures_enabled: bool = True,
        reconnect_delay: float = 5.0,
        recv_timeout: float = 20.0,
        spot_url: str | None = None,
        futures_url: str | None = None,
        futures_fallback_urls: Sequence[str] | None = None,
        on_stream_error: StreamErrorHandler | None = None,
    ) -> None:
        self.on_ticker = on_ticker
        self.spot_enabled = spot_enabled
        self.futures_enabled = futures_enabled
        self.reconnect_delay = reconnect_delay
        # 允许测试传入亚秒超时；生产默认 20s
        self.recv_timeout = max(0.05, float(recv_timeout))
        self.on_stream_error = on_stream_error
        self.spot_url = (spot_url or self.SPOT_URL).strip()
        primary = (futures_url or self.FUTURES_URL).strip()
        user_fallbacks = (
            list(futures_fallback_urls)
            if futures_fallback_urls is not None
            else list(DEFAULT_FUTURES_FALLBACKS)
        )
        # 旧配置若仍写 fstream.binance.com，也会把可用镜像放在最前
        self.futures_urls = self._dedupe_urls(
            [DEFAULT_FUTURES_URL, primary, *user_fallbacks, *DEFAULT_FUTURES_FALLBACKS]
        )
        self._running = False
        self._last_msg: dict[str, float] = {"spot": 0.0, "usdt_m": 0.0}
        self._active_url: dict[str, str] = {}

    @staticmethod
    def _dedupe_urls(urls: Sequence[str]) -> list[str]:
        out: list[str] = []
        for raw in urls:
            u = (raw or "").strip()
            if u and u not in out:
                out.append(u)
        return out

    @property
    def last_message_age(self) -> dict[str, float]:
        now = time.monotonic()
        return {k: now - v if v else 9999 for k, v in self._last_msg.items()}

    @property
    def active_urls(self) -> dict[str, str]:
        return dict(self._active_url)

    async def run(self) -> None:
        self._running = True
        tasks = []
        if self.spot_enabled:
            tasks.append(asyncio.create_task(self._stream_loop([self.spot_url], "spot")))
        if self.futures_enabled:
            tasks.append(asyncio.create_task(self._stream_loop(self.futures_urls, "usdt_m")))
        if not tasks:
            return
        await asyncio.gather(*tasks)

    async def stop(self) -> None:
        self._running = False

    def _emit_error(self, market: str, msg: str) -> None:
        logger.warning("WS %s: %s", market, msg)
        if self.on_stream_error:
            try:
                self.on_stream_error(f"{market}: {msg}")
            except Exception:
                pass

    async def _stream_loop(self, urls: Sequence[str], market: str) -> None:
        if not urls:
            return
        idx = 0
        while self._running:
            url = urls[idx % len(urls)]
            try:
                await self._stream_once(url, market)
            except SilentStreamError as exc:
                self._emit_error(market, str(exc))
                if len(urls) > 1:
                    idx = (idx + 1) % len(urls)
                    next_url = urls[idx]
                    logger.warning(
                        "WS %s silent on %s — failover to %s",
                        market,
                        url,
                        next_url,
                    )
                await asyncio.sleep(self.reconnect_delay)
            except Exception as exc:
                self._emit_error(
                    market,
                    f"error on {url}: {exc}; reconnect in {self.reconnect_delay}s",
                )
                await asyncio.sleep(self.reconnect_delay)

    async def _stream_once(self, url: str, market: str) -> None:
        self._active_url[market] = url
        async with websockets.connect(url, ping_interval=20, open_timeout=15) as ws:
            logger.info("WS connected: %s (%s)", market, url)
            got_any = False
            while self._running:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=self.recv_timeout)
                except asyncio.TimeoutError as exc:
                    detail = (
                        f"connected but no data for {self.recv_timeout:g}s via {url}"
                    )
                    if not got_any:
                        raise SilentStreamError(detail) from exc
                    # 曾有数据后中断：同样切线/重连
                    raise SilentStreamError(detail) from exc
                got_any = True
                self._last_msg[market] = time.monotonic()
                data = json.loads(raw)
                # combined stream: {"stream":"...","data":...}
                if isinstance(data, dict) and "data" in data:
                    data = data["data"]
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if isinstance(item, dict):
                        await self.on_ticker(item, market)
