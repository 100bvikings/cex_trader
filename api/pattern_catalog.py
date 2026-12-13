"""K 线形态目录：展示元数据 + 启停（启用参与打分，停用仅图表标注）。"""

from __future__ import annotations

from typing import Any

from core.patterns.builtin import BUILTIN_PATTERNS

# 统一中文名 / 方向 / 说明（对齐币安「交易机会 · K线形态」命名，已有形态去重保留）
PATTERN_META: dict[str, dict[str, str]] = {
    "bullish_engulfing": {
        "label": "阳包阴",
        "short": "阳包",
        "direction": "bull",
        "description": "阴线后更大阳线完全覆盖前实体，底部反转（币安：阳包阴）。",
        "binance_name": "阳包阴",
    },
    "bearish_engulfing": {
        "label": "阴包阳",
        "short": "阴包",
        "direction": "bear",
        "description": "阳线后更大阴线完全覆盖前实体，顶部反转（币安：阴包阳）。",
        "binance_name": "阴包阳",
    },
    "hammer": {
        "label": "锤子线",
        "short": "锤子",
        "direction": "bull",
        "description": "下跌后下影线较长、实体靠上，探底反弹。",
        "binance_name": "锤子线",
    },
    "inverted_hammer": {
        "label": "倒锤子",
        "short": "倒锤",
        "direction": "bull",
        "description": "下跌后上影线较长、实体靠下，需确认的潜在底部（系统扩展）。",
        "binance_name": "",
    },
    "hanging_man": {
        "label": "上吊线",
        "short": "上吊",
        "direction": "bear",
        "description": "上涨后出现长下影小实体，顶部承压（币安：上吊线）。",
        "binance_name": "上吊线",
    },
    "shooting_star": {
        "label": "流星线",
        "short": "流星",
        "direction": "bear",
        "description": "上涨后上影线很长、实体靠下，常见见顶（系统扩展）。",
        "binance_name": "",
    },
    "long_upper_shadow": {
        "label": "长上影线",
        "short": "长上影",
        "direction": "bear",
        "description": "上影占振幅比例高，上方抛压明显（系统扩展）。",
        "binance_name": "",
    },
    "long_lower_shadow": {
        "label": "长下影线",
        "short": "长下影",
        "direction": "bull",
        "description": "下影占振幅比例高，下方承接明显（系统扩展）。",
        "binance_name": "",
    },
    "dark_cloud_cover": {
        "label": "乌云盖顶",
        "short": "乌云",
        "direction": "bear",
        "description": "阳线后高开阴线深入前阳实体，顶部承压。",
        "binance_name": "乌云盖顶",
    },
    "piercing_line": {
        "label": "刺透线",
        "short": "刺透",
        "direction": "bull",
        "description": "阴线后低开阳线深入前阴实体，底部反转。",
        "binance_name": "刺透线",
    },
    "morning_star": {
        "label": "早晨之星",
        "short": "晨星",
        "direction": "bull",
        "description": "大阴 + 小实体 + 大阳三根组合，底部反转。",
        "binance_name": "早晨之星",
    },
    "evening_star": {
        "label": "黄昏之星",
        "short": "暮星",
        "direction": "bear",
        "description": "大阳 + 小实体 + 大阴三根组合，顶部反转。",
        "binance_name": "黄昏之星",
    },
    "three_white_soldiers": {
        "label": "三个白兵",
        "short": "三兵",
        "direction": "bull",
        "description": "连续三根实体阳线推进，连阳续涨。",
        "binance_name": "三个白兵",
    },
    "three_black_crows": {
        "label": "三只乌鸦",
        "short": "三鸦",
        "direction": "bear",
        "description": "连续三根实体阴线推进，连阴续跌。",
        "binance_name": "三只乌鸦",
    },
    "three_outside_up": {
        "label": "三外升",
        "short": "三外升",
        "direction": "bull",
        "description": "看涨吞没后第三根阳线收更高，底部反转确认。",
        "binance_name": "三外升",
    },
    "three_outside_down": {
        "label": "三外降",
        "short": "三外降",
        "direction": "bear",
        "description": "看跌吞没后第三根阴线收更低，顶部反转确认。",
        "binance_name": "三外降",
    },
    "rising_three_methods": {
        "label": "上升三法",
        "short": "升三法",
        "direction": "bull",
        "description": "大阳后三根回落小K落在振幅内，再大阳突破，顺势上涨。",
        "binance_name": "上升三法",
    },
    "falling_three_methods": {
        "label": "下降三法",
        "short": "降三法",
        "direction": "bear",
        "description": "大阴后三根反弹小K落在振幅内，再大阴跌破，顺势下跌。",
        "binance_name": "下降三法",
    },
    "breakout_high": {
        "label": "突破前高",
        "short": "突破",
        "direction": "bull",
        "description": "收盘突破近期高点且收在振幅偏上（系统扩展）。",
        "binance_name": "",
    },
    "breakdown_low": {
        "label": "跌破前低",
        "short": "跌破",
        "direction": "bear",
        "description": "收盘跌破近期低点且收在振幅偏下（系统扩展）。",
        "binance_name": "",
    },
    "double_top": {
        "label": "M顶",
        "short": "M顶",
        "direction": "bear",
        "description": "两峰值接近后跌破颈线，顶部反转。",
        "binance_name": "M顶",
    },
    "double_bottom": {
        "label": "W底",
        "short": "W底",
        "direction": "bull",
        "description": "两谷值接近后突破颈线，底部反转。",
        "binance_name": "W底",
    },
    "triple_top": {
        "label": "三重顶",
        "short": "三顶",
        "direction": "bear",
        "description": "三峰接近后跌破颈线，顶部反转。",
        "binance_name": "三重顶",
    },
    "triple_bottom": {
        "label": "三重底",
        "short": "三底",
        "direction": "bull",
        "description": "三谷接近后突破颈线，底部反转。",
        "binance_name": "三重底",
    },
    "head_and_shoulders": {
        "label": "头肩顶",
        "short": "头肩顶",
        "direction": "bear",
        "description": "左肩-头-右肩（头最高）跌破颈线，顶部反转。",
        "binance_name": "头肩顶",
    },
    "inverse_head_and_shoulders": {
        "label": "头肩底",
        "short": "头肩底",
        "direction": "bull",
        "description": "左肩-头-右肩（头最低）突破颈线，底部反转。",
        "binance_name": "头肩底",
    },
    "rising_wedge": {
        "label": "上升楔形",
        "short": "升楔",
        "direction": "bear",
        "description": "高低点同步抬升且收敛，向下跌破 → 顶部反转。",
        "binance_name": "上升楔形",
    },
    "falling_wedge": {
        "label": "下降楔形",
        "short": "降楔",
        "direction": "bull",
        "description": "高低点同步下移且收敛，向上突破 → 底部反转。",
        "binance_name": "下降楔形",
    },
    "ascending_triangle": {
        "label": "上升三角",
        "short": "升三角",
        "direction": "bull",
        "description": "高点近似水平、低点抬升，向上突破，顺势上涨。",
        "binance_name": "上升三角",
    },
    "descending_triangle": {
        "label": "下降三角",
        "short": "降三角",
        "direction": "bear",
        "description": "低点近似水平、高点下移，向下跌破，顺势下跌。",
        "binance_name": "下降三角",
    },
    "rising_flag": {
        "label": "上升旗形",
        "short": "升旗",
        "direction": "bull",
        "description": "急涨旗杆后下行整理，再向上突破，顺势上涨。",
        "binance_name": "上升旗形",
    },
    "falling_flag": {
        "label": "下降旗形",
        "short": "降旗",
        "direction": "bear",
        "description": "急跌旗杆后上行整理，再向下跌破，顺势下跌。",
        "binance_name": "下降旗形",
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
                "binance_name": meta.get("binance_name") or None,
                "enabled": enabled,
                "mode": "scoring" if enabled else "chart_only",
                "score": abs(float(scores.get(pid, 0) or 0)),
                "score_is_magnitude": True,
                "alert_delta": (
                    abs(float(scores.get(pid, 0) or 0))
                    if meta.get("direction") == "bull"
                    else -abs(float(scores.get(pid, 0) or 0))
                ),
                "implemented": True,
                "source": "binance" if meta.get("binance_name") else "system",
            }
        )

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
                "binance_name": raw.get("binance_name"),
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
            "from_binance": sum(1 for x in items if x.get("binance_name")),
        },
        "hint": "启用：参与技术面打分；停用：仅 K 线标注。分值存强度（正数）：偏多告警看涨+/看跌-；合约空头共振用绝对值作权重。",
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
