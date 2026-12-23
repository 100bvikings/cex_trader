"""健康检查 HTTP 服务。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


async def run_health_server(
    port: int,
    status_provider: Any,
    *,
    stop_event: asyncio.Event | None = None,
) -> None:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            if b"/health" in line or b"GET" in line:
                payload = status_provider()
                if asyncio.iscoroutine(payload):
                    payload = await payload
                body = json.dumps(payload).encode()
                resp = (
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
                )
            else:
                resp = b"HTTP/1.1 404 Not Found\r\n\r\n"
            writer.write(resp)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "0.0.0.0", port)
    logger.info("Health server on :%s/health", port)
    async with server:
        if stop_event:
            await stop_event.wait()
        else:
            await server.serve_forever()
