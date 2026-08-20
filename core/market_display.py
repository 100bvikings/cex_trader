"""行情页展示规则（24h 涨幅榜门槛等）。"""

from __future__ import annotations

from typing import Any


def gainer_min_quote_volume_24h(config: dict[str, Any]) -> float:
    """24h 涨幅榜最低成交额。0 表示与币安一致（仅 TRADING + 涨幅排序）。"""
    return float(
        config.get("runtime", {})
        .get("market_display", {})
        .get("min_quote_volume_24h", 1_000_000)
    )


def passes_gainer_display(row: dict[str, Any], min_vol: float) -> bool:
    if min_vol <= 0:
        return True
    return float(row.get("quote_volume_24h") or 0) >= min_vol
