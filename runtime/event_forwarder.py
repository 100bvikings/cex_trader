"""Monitor → API 容器：转发 WebSocket 事件。"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


def forward_event(config: dict[str, Any], event: dict[str, Any]) -> None:
    runtime = config.get("runtime", {})
    url = str(runtime.get("event_forward_url") or "").strip()
    if not url:
        return
    secret = str(runtime.get("internal_api_secret") or "")
    headers: dict[str, str] = {}
    if secret:
        headers["X-Internal-Secret"] = secret
    try:
        httpx.post(url, json=event, headers=headers, timeout=2.0)
    except Exception as exc:
        logger.debug("Event forward failed: %s", exc)
