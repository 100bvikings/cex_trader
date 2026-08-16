"""行情分页查询 — 减少首屏 payload。"""

from __future__ import annotations

import sqlite3
from typing import Any

from core.market_sectors import filter_rows_by_tab
from core.market_stats import from_ath_pct


def _row_to_quote(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    price = float(item.get("price") or 0)
    ath = item.get("ath_price")
    item["from_ath_pct"] = from_ath_pct(price, float(ath) if ath is not None else None)
    return item


def _sort_rows(rows: list[dict[str, Any]], order_by: str, order_dir: str) -> list[dict[str, Any]]:
    reverse = order_dir != "asc"

    def key_fn(r: dict[str, Any]) -> Any:
        if order_by == "symbol":
            return str(r.get("symbol", ""))
        if order_by == "from_ath_pct":
            val = r.get("from_ath_pct")
            return val if val is not None else float("-inf")
        if order_by == "updated_at":
            return str(r.get("updated_at", ""))
        val = r.get(order_by)
        if val is None:
            return float("-inf")
        return val

    return sorted(rows, key=key_fn, reverse=reverse)


def _search_rows(rows: list[dict[str, Any]], q: str) -> list[dict[str, Any]]:
    needle = q.strip().upper()
    if not needle:
        return rows
    out: list[dict[str, Any]] = []
    for r in rows:
        sym = str(r.get("symbol", "")).upper()
        base = sym.replace("USDT", "")
        if needle in sym or needle in base:
            out.append(r)
    return out


def fetch_market_quotes_paged(
    db: Any,
    *,
    market: str = "spot",
    tab: str = "all",
    order_by: str = "change_5m_pct",
    order_dir: str = "desc",
    limit: int = 50,
    offset: int = 0,
    search: str = "",
) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)

    with db.session() as conn:
        rows = db.list_market_snapshots(conn, market=market, order_by=order_by)
    items = [_row_to_quote(r) for r in rows]
    items = filter_rows_by_tab(items, tab)
    items = _search_rows(items, search)
    items = _sort_rows(items, order_by, order_dir)
    total = len(items)
    page_items = items[offset : offset + limit]
    return {
        "items": page_items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def fetch_market_quotes_all(
    db: Any,
    *,
    market: str = "spot",
    order_by: str = "change_5m_pct",
) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = db.list_market_snapshots(conn, market=market, order_by=order_by)
    return [_row_to_quote(r) for r in rows]
