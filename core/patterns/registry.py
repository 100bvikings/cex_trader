"""形态注册表。"""

from __future__ import annotations

from core.patterns.builtin import BUILTIN_PATTERNS

REGISTRY = dict(BUILTIN_PATTERNS)


def get_detector(pattern_id: str):
    return REGISTRY.get(pattern_id)
