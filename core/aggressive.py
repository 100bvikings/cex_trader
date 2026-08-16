"""妖币激进模式 — 配置覆盖。"""

from __future__ import annotations

import copy
from typing import Any


def apply_aggressive_mode(config: dict[str, Any]) -> dict[str, Any]:
    """若 aggressive_mode.enabled，合并妖币专用参数。"""
    ag = config.get("aggressive_mode", {})
    if not ag.get("enabled"):
        return config

    cfg = copy.deepcopy(config)

    for key in ("pump", "scoring", "trading", "alerts"):
        if key in ag:
            _deep_merge(cfg.setdefault(key, {}), ag[key])

    if "sell_risk" in ag:
        _deep_merge(cfg.setdefault("scoring", {}).setdefault("sell_risk", {}), ag["sell_risk"])

    return cfg


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base
