"""只读 API 侧组装 monitor 健康信息（含信号源）。

生产 external 模式下 api 容器没有 monitor_ref，总览拿不到 LiveMonitor.health()。
优先拉 monitor:8080/health；失败则读库里落盘的快照。
"""

from __future__ import annotations

import logging
from typing import Any

from core.signal_sources import SOURCE_META
from runtime.state_store import load_monitor_stats, load_signal_sources

logger = logging.getLogger(__name__)


def placeholder_signal_sources(*, detail: str = "等待监控心跳…") -> list[dict[str, Any]]:
    """无实时数据时的占位，保证总览始终能渲染信号源条。"""
    items: list[dict[str, Any]] = []
    for sid in ("binance_market", "upbit_listing"):
        meta = SOURCE_META.get(sid) or {}
        items.append(
            {
                "id": sid,
                "name": meta.get("name") or sid,
                "name_zh": meta.get("name_zh") or sid,
                "short_zh": meta.get("short_zh") or sid,
                "status": "unknown",
                "detail": detail,
                "last_ok_at": None,
                "last_error": None,
                "channels": [],
                "force_open": sid == "upbit_listing",
                "force_open_side": "LONG" if sid == "upbit_listing" else None,
                "force_open_label_zh": "强制开LONG" if sid == "upbit_listing" else "条件开仓",
            }
        )
    return items


def fetch_monitor_health_http(config: dict[str, Any] | None) -> dict[str, Any] | None:
    """从 monitor 健康口拉完整 health（含 signal_sources）。"""
    cfg = config or {}
    runtime = cfg.get("runtime") or {}
    url = str(
        runtime.get("monitor_health_url")
        or "http://monitor:8080/health"
    ).strip()
    if not url:
        return None
    try:
        import httpx

        with httpx.Client(timeout=2.0) as client:
            resp = client.get(url)
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.debug("monitor health fetch failed (%s): %s", url, exc)
        return None


def resolve_monitor_status(
    db: Any,
    config: dict[str, Any] | None = None,
    *,
    monitor_ref: Any | None = None,
) -> dict[str, Any]:
    """供 bootstrap /api/health 使用：始终尽量带上 signal_sources。"""
    if monitor_ref is not None and hasattr(monitor_ref, "health"):
        try:
            payload = dict(monitor_ref.health())
            if payload.get("signal_sources"):
                return payload
        except Exception as exc:
            logger.debug("monitor_ref.health failed: %s", exc)

    remote = fetch_monitor_health_http(config)
    if remote and remote.get("signal_sources"):
        return remote

    payload: dict[str, Any] = dict(remote or {})
    with db.session() as conn:
        stats = load_monitor_stats(db, conn)
        if stats and not payload.get("tickers_processed"):
            payload.setdefault("tickers_processed", stats.get("tickers"))
            payload.setdefault("alerts", stats.get("alerts"))
            payload.setdefault("started", stats.get("started"))
        snap = load_signal_sources(db, conn)
    if snap:
        payload["signal_sources"] = snap
    else:
        payload.setdefault(
            "signal_sources",
            placeholder_signal_sources(
                detail="监控未写入状态（请确认 monitor 已启动）"
            ),
        )
    payload.setdefault("status", "ok" if snap or remote else "degraded")
    return payload
