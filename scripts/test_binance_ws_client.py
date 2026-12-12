"""BinanceWSClient：静默连接超时 + URL 故障转移。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from binance.ws_client import BinanceWSClient, SilentStreamError


class _FakeWS:
    def __init__(self, *, messages: list[Any] | None = None, hang: bool = False) -> None:
        self._messages = list(messages or [])
        self._hang = hang
        self.closed = False

    async def recv(self) -> Any:
        if self._hang:
            await asyncio.sleep(3600)
            return ""
        if not self._messages:
            await asyncio.sleep(3600)
            return ""
        return self._messages.pop(0)

    async def __aenter__(self) -> "_FakeWS":
        return self

    async def __aexit__(self, *args: Any) -> None:
        self.closed = True


def test_defaults_prefer_binancefuture_mirror() -> None:
    client = BinanceWSClient(AsyncMock(), spot_enabled=False, futures_enabled=True)
    assert "binancefuture.com" in client.futures_urls[0]
    assert any("fstream.binance.com" in u for u in client.futures_urls[1:])


def test_silent_stream_failsover_to_next_url() -> None:
    received: list[tuple[dict, str]] = []
    errors: list[str] = []

    async def on_ticker(item: dict, market: str) -> None:
        received.append((item, market))

    client = BinanceWSClient(
        on_ticker,
        spot_enabled=False,
        futures_enabled=True,
        reconnect_delay=0.01,
        recv_timeout=0.05,
        futures_url="wss://silent.example/ws",
        futures_fallback_urls=["wss://good.example/ws"],
        on_stream_error=errors.append,
    )

    connects: list[str] = []

    def fake_connect(url: str, **kwargs: Any) -> _FakeWS:
        connects.append(url)
        # 仅 good.example 出数；其余（含默认镜像 / silent）均静默以触发 failover
        if "good.example" in url:
            return _FakeWS(messages=['[{"s":"BTCUSDT","c":"1"}]'])
        return _FakeWS(hang=True)

    async def _run() -> None:
        with patch("binance.ws_client.websockets.connect", side_effect=fake_connect):
            task = asyncio.create_task(client.run())
            for _ in range(200):
                if received:
                    break
                await asyncio.sleep(0.02)
            await client.stop()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(_run())
    assert any("good.example" in u for u in connects)
    assert received and received[0][0]["s"] == "BTCUSDT"
    assert any("no data" in e for e in errors)


def test_stream_once_raises_silent_when_no_frames() -> None:
    client = BinanceWSClient(
        AsyncMock(),
        spot_enabled=False,
        futures_enabled=True,
        recv_timeout=0.05,
    )
    client._running = True

    async def _run() -> None:
        with patch(
            "binance.ws_client.websockets.connect",
            return_value=_FakeWS(hang=True),
        ):
            try:
                await client._stream_once("wss://x", "usdt_m")
                raise AssertionError("expected SilentStreamError")
            except SilentStreamError as exc:
                assert "no data" in str(exc)

    asyncio.run(_run())


def main() -> None:
    test_defaults_prefer_binancefuture_mirror()
    test_silent_stream_failsover_to_next_url()
    test_stream_once_raises_silent_when_no_frames()
    print("test_binance_ws_client: OK")


if __name__ == "__main__":
    main()
