"""API 只读模式下，写请求转发至 monitor 内网。"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response


WRITE_ROUTES = frozenset(
    {
        ("POST", "/api/positions/close-all"),
        ("POST", "/api/positions/close-exchange"),
        ("POST", "/api/account/deposit"),
        ("POST", "/api/account/withdraw"),
        ("POST", "/api/account/transfer"),
        ("POST", "/api/futures/open"),
        ("PATCH", "/api/strategy/config"),
        ("PATCH", "/api/strategy/patterns"),
    }
)


def is_write_route(method: str, path: str) -> bool:
    if (method, path) in WRITE_ROUTES:
        return True
    if method == "POST" and path.startswith("/api/positions/") and path.endswith("/close"):
        return True
    if method == "POST" and path == "/api/chart-labels":
        return True
    if method in ("PATCH", "DELETE") and path.startswith("/api/chart-labels/"):
        return True
    return False


async def proxy_write_request(request: Request, write_proxy_url: str) -> Response:
    base = write_proxy_url.rstrip("/")
    url = f"{base}{request.url.path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"
    headers: dict[str, str] = {}
    auth = request.headers.get("Authorization")
    if auth:
        headers["Authorization"] = auth
    content_type = request.headers.get("Content-Type")
    if content_type:
        headers["Content-Type"] = content_type
    body = await request.body()
    timeout = httpx.Timeout(120.0, connect=10.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(request.method, url, content=body, headers=headers)
    except httpx.TimeoutException:
        return JSONResponse(
            status_code=504,
            content={"detail": "Write proxy timed out waiting for monitor"},
        )
    try:
        data: Any = resp.json()
    except Exception:
        return Response(content=resp.content, status_code=resp.status_code)
    return JSONResponse(content=data, status_code=resp.status_code)
