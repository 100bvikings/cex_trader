"""Binance WebSocket（Spot + USDT-M）。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Awaitable

import websockets
from websockets.asyncio.client import ClientConnection

logger = logging.getLogger(__name__)

TickerHandler = Callable[[dict[str, Any], str], Awaitable[None]]


class BinanceWSClient:
    SPOT_URL = "wss://stream.binance.com:9443/ws/!miniTicker@arr"
    FUTURES_URL = "wss://fstream.binance.com/ws/!ticker@arr"

    def __init__(
        self,
        on_ticker: TickerHandler,
        *,
        spot_enabled: bool = True,
        futures_enabled: bool = True,
        reconnect_delay: float = 5.0,
    ) -> None:
        self.on_ticker = on_ticker
        self.spot_enabled = spot_enabled
        self.futures_enabled = futures_enabled
        self.reconnect_delay = reconnect_delay
        self._running = False
        self._last_msg: dict[str, float] = {"spot": 0.0, "usdt_m": 0.0}

    @property
    def last_message_age(self) -> dict[str, float]:
        import time

        now = time.monotonic()
        return {k: now - v if v else 9999 for k, v in self._last_msg.items()}

    async def run(self) -> None:
        self._running = True
        tasks = []
        if self.spot_enabled:
            tasks.append(asyncio.create_task(self._stream(self.SPOT_URL, "spot")))
        if self.futures_enabled:
            tasks.append(asyncio.create_task(self._stream(self.FUTURES_URL, "usdt_m")))
        await asyncio.gather(*tasks)

    async def stop(self) -> None:
        self._running = False

    async def _stream(self, url: str, market: str) -> None:
        import time

        while self._running:
            try:
                async with websockets.connect(url, ping_interval=20) as ws:
                    logger.info("WS connected: %s", market)
                    async for raw in ws:
                        if not self._running:
                            break
                        self._last_msg[market] = time.monotonic()
                        data = json.loads(raw)
                        items = data if isinstance(data, list) else [data]
                        for item in items:
                            await self.on_ticker(item, market)
            except Exception as exc:
                logger.warning("WS %s error: %s, reconnect in %ss", market, exc, self.reconnect_delay)
                await asyncio.sleep(self.reconnect_delay)
