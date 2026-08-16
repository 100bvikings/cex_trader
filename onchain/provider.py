"""链上数据 Provider 抽象（预留 The Graph / Custom）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class HolderStats:
    top100_pct: float | None = None
    holder_count: int | None = None
    holder_count_change_7d_pct: float | None = None


class OnChainProvider(Protocol):
    def fetch_holder_stats(self, symbol: str) -> HolderStats | None: ...


class NullOnChainProvider:
    def fetch_holder_stats(self, symbol: str) -> HolderStats | None:
        return None


def create_onchain_provider(config: dict[str, Any]) -> OnChainProvider:
    cfg = config.get("onchain", {})
    if not cfg.get("enabled"):
        return NullOnChainProvider()
    provider = cfg.get("provider", "the_graph")
    if provider == "the_graph":
        from onchain.the_graph import TheGraphProvider

        return TheGraphProvider(cfg)
    if provider == "custom":
        from onchain.custom_http import CustomHttpProvider

        return CustomHttpProvider(cfg)
    return NullOnChainProvider()
