"""K 线形态目录：展示元数据 + 启停（启用参与打分，停用仅图表标注）。"""

from __future__ import annotations

from typing import Any

from core.patterns.builtin import BUILTIN_PATTERNS

# 统一中文名 / 方向 / 说明（后续可按币安名单扩）
PATTERN_META: dict[str, dict[str, str]] = {
    "bullish_engulfing": {
        "label": "看涨吞没",
        "short": "阳吞",
        "direction": "bull",
        "description": "阴线后出现更大阳线完全覆盖前一根实体，偏反转向上。",
    },
    "bearish_engulfing": {
        "label": "看跌吞没",
        "short": "阴吞",
        "direction": "bear",
        "description": "阳线后出现更大阴线完全覆盖前一根实体，偏反转向下。",
    },
    "hammer": {
        "label": "锤子线",
        "short": "锤子",
        "direction": "bull",
        "description": "下跌后下影线较长、实体靠上，常见底部试探。",
    },
    "inverted_hammer": {
        "label": "倒锤子",
        "short": "倒锤",
        "direction": "bull",
        "description": "下跌后上影线较长、实体靠下，需后续确认的潜在底部。",
    },
    "hanging_man": {
        "label": "吊颈线",
        "short": "吊颈",
        "direction": "bear",
        "description": "上涨后出现类似锤子形态，偏顶部警示。",
    },
    "shooting_star": {
        "label": "流星线",
        "short": "流星",
        "direction": "bear",
        "description": "上涨后上影线很长、实体靠下，常见见顶信号。",
    },
    "long_upper_shadow": {
        "label": "长上影线",
        "short": "长上影",
        "direction": "bear",
        "description": "上影占振幅比例高，上方抛压明显。",
    },
    "long_lower_shadow": {
        "label": "长下影线",
        "short": "长下影",
        "direction": "bull",
        "description": "下影占振幅比例高，下方承接明显。",
    },
    "dark_cloud_cover": {
        "label": "乌云盖顶",
        "short": "乌云",
        "direction": "bear",
        "description": "阳线后高开阴线深入前阳实体，偏顶部反转。",
    },
    "piercing_line": {
        "label": "刺透形态",
        "short": "刺透",
        "direction": "bull",
        "description": "阴线后低开阳线深入前阴实体，偏底部反转。",
    },
    "morning_star": {
        "label": "晨星",
        "short": "晨星",
        "direction": "bull",
        "description": "大阴 + 小实体 + 大阳的三根组合，底部反转。",
    },
    "evening_star": {
        "label": "暮星",
        "short": "暮星",
        "direction": "bear",
        "description": "大阳 + 小实体 + 大阴的三根组合，顶部反转。",
    },
    "three_white_soldiers": {
        "label": "三白兵",
        "short": "三兵",
        "direction": "bull",
        "description": "连续三根实体阳线推进，偏延续上涨。",
    },
    "three_black_crows": {
        "label": "三只乌鸦",
        "short": "三鸦",
        "direction": "bear",
        "description": "连续三根实体阴线推进，偏延续下跌。",
    },
    "breakout_high": {
        "label": "突破前高",
        "short": "突破",
        "direction": "bull",
        "description": "收盘突破近期高点且收在振幅偏上，偏突破追多。",
    },
    "breakdown_low": {
        "label": "跌破前低",
        "short": "跌破",
        "direction": "bear",
        "description": "收盘跌破近期低点且收在振幅偏下，偏破位追空。",
    },
    "double_top": {
        "label": "双顶 (M顶)",
        "short": "M顶",
        "direction": "bear",
        "description": "两峰值接近后回落，偏顶部反转。",
    },
    "double_bottom": {
        "label": "双底 (W底)",
        "short": "W底",
        "direction": "bull",
        "description": "两谷值接近后反弹，偏底部反转。",
    },
}

ACTIVE_KEY = "scoring.dimensions.technical.patterns.active"
ENABLED_MASTER_KEY = "scoring.dimensions.technical.patterns.enabled"
SCORES_PREFIX = "scoring.dimensions.technical.patterns.scores"


def pattern_labels_short() -> dict[str, str]:
    return {pid: meta.get("short", pid) for pid, meta in PATTERN_META.items()}


def list_patterns(config: dict[str, Any]) -> dict[str, Any]:
    pat_cfg = (
        config.get("scoring", {})
        .get("dimensions", {})
        .get("technical", {})
        .get("patterns", {})
        or {}
    )
    master_enabled = bool(pat_cfg.get("enabled", True))
    active = list(pat_cfg.get("active") or [])
    active_set = set(active)
    scores = pat_cfg.get("scores") or {}

    items: list[dict[str, Any]] = []
    for pid in BUILTIN_PATTERNS:
        meta = PATTERN_META.get(pid, {})
        enabled = pid in active_set
        items.append(
            {
                "id": pid,
                "label": meta.get("label", pid),
                "short": meta.get("short", pid[:4]),
                "direction": meta.get("direction", "neutral"),
                "description": meta.get("description", ""),
                "enabled": enabled,
                "mode": "scoring" if enabled else "chart_only",
                "score": float(scores.get(pid, 0) or 0),
                "implemented": True,
                "source": "builtin",
            }
        )

    # 预留：未来从币安导入但尚未实现检测器的条目可挂在 catalog_extra
    extras = list(pat_cfg.get("catalog_extra") or [])
    for raw in extras:
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        pid = str(raw["id"])
        if pid in BUILTIN_PATTERNS:
            continue
        items.append(
            {
                "id": pid,
                "label": raw.get("label") or pid,
                "short": raw.get("short") or pid[:4],
                "direction": raw.get("direction") or "neutral",
                "description": raw.get("description") or "",
                "enabled": False,
                "mode": "pending",
                "score": 0.0,
                "implemented": False,
                "source": raw.get("source") or "binance",
            }
        )

    enabled_count = sum(1 for x in items if x.get("enabled"))
    return {
        "master_enabled": master_enabled,
        "active_key": ACTIVE_KEY,
        "items": items,
        "stats": {
            "total": len(items),
            "enabled": enabled_count,
            "chart_only": sum(1 for x in items if x.get("mode") == "chart_only"),
            "pending": sum(1 for x in items if x.get("mode") == "pending"),
        },
        "hint": "启用：参与技术面打分；停用：不参与打分，仍可在 K 线图标注。",
    }


def build_active_list(
    current_active: list[str],
    pattern_id: str,
    *,
    enabled: bool,
) -> list[str]:
    if pattern_id not in BUILTIN_PATTERNS:
        raise ValueError(f"unknown or unimplemented pattern: {pattern_id}")
    result: list[str] = []
    seen: set[str] = set()
    for pid in current_active:
        if pid not in BUILTIN_PATTERNS:
            continue
        if pid == pattern_id and not enabled:
            continue
        if pid not in seen:
            result.append(pid)
            seen.add(pid)
    if enabled and pattern_id not in seen:
        result.append(pattern_id)
    builtin_order = {pid: i for i, pid in enumerate(BUILTIN_PATTERNS)}
    result.sort(key=lambda p: builtin_order.get(p, 999))
    return result
