"""量化策略备选池：系统已有策略 + 后续币安候选。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_POOL_PATH = Path(__file__).resolve().parent / "catalog" / "quant_strategy_pool.json"

_STATUS_LABELS = {
    "live": "已落地",
    "candidate": "备选参考",
    "disabled": "已停用",
}

_CATEGORY_LABELS = {
    "signal": "信号",
    "entry": "开仓",
    "exit": "离场",
    "filter": "过滤",
    "event": "事件",
    "overlay": "覆盖模式",
    "sizing": "仓位",
}


def _load_pool() -> dict[str, Any]:
    if not _POOL_PATH.exists():
        return {"version": 1, "hint": "", "items": []}
    try:
        data = json.loads(_POOL_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"version": 1, "items": []}
    except Exception as exc:
        logger.warning("Failed to load quant strategy pool: %s", exc)
        return {"version": 1, "hint": "", "items": []}


def list_quant_strategies() -> dict[str, Any]:
    pool = _load_pool()
    items_raw = pool.get("items") or []
    items: list[dict[str, Any]] = []
    for raw in items_raw:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        status = str(raw.get("status") or "candidate")
        category = str(raw.get("category") or "signal")
        items.append(
            {
                "id": str(raw["id"]),
                "name": str(raw.get("name") or raw["id"]),
                "status": status,
                "status_label": _STATUS_LABELS.get(status, status),
                "category": category,
                "category_label": _CATEGORY_LABELS.get(category, category),
                "summary": str(raw.get("summary") or ""),
                "source": str(raw.get("source") or "system"),
                "refs": list(raw.get("refs") or []),
            }
        )

    by_status: dict[str, int] = {}
    for it in items:
        by_status[it["status"]] = by_status.get(it["status"], 0) + 1

    return {
        "hint": pool.get("hint")
        or "系统策略与币安量化策略备选池。候选仅供参考，不自动跟单。",
        "version": pool.get("version", 1),
        "items": items,
        "stats": {
            "total": len(items),
            "live": by_status.get("live", 0),
            "candidate": by_status.get("candidate", 0),
            "disabled": by_status.get("disabled", 0),
        },
    }
