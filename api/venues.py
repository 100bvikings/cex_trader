"""多交易所 venues API 组装。"""

from __future__ import annotations

from typing import Any

from exchanges.registry import (
    fetch_venue_accounts,
    list_venue_descriptors,
    venues_aggregate,
)


def build_venues_list(config: dict[str, Any]) -> dict[str, Any]:
    items = list_venue_descriptors(config)
    return {
        "items": items,
        "best_price": bool((config.get("exchanges") or {}).get("best_price", True)),
        "preference": list((config.get("exchanges") or {}).get("preference") or []),
    }


def build_venues_balances(
    config: dict[str, Any],
    *,
    venue: str | None = None,
) -> dict[str, Any]:
    accounts = fetch_venue_accounts(config, venue=venue)
    return {
        "items": accounts,
        "aggregate": venues_aggregate(accounts),
        "venue": (venue or "all").lower() or "all",
    }
