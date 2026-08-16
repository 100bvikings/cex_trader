"""The Graph Provider — 预留。"""

from __future__ import annotations

from typing import Any

from onchain.provider import HolderStats, OnChainProvider


class TheGraphProvider(OnChainProvider):
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    def fetch_holder_stats(self, symbol: str) -> HolderStats | None:
        # Phase 9: 实现 GraphQL 查询
        return None
