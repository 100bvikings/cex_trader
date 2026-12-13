"""行情分页查询 — SQL LIMIT/OFFSET，复杂 Tab 回退内存过滤。"""

from __future__ import annotations

import sqlite3
from typing import Any

from core.market_display import passes_gainer_display
from core.market_sectors import filter_rows_by_tab
from core.market_stats import from_ath_pct

_LEGACY_TABS = frozenset({"meme", "ai", "active", "stock", "stocks", "股票"})
_LEGACY_ORDER = frozenset({"from_ath_pct"})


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


def _apply_gainer_filter(
    rows: list[dict[str, Any]],
    *,
    order_by: str,
    min_quote_volume_24h: float | None,
) -> list[dict[str, Any]]:
    if order_by != "change_24h_pct" or min_quote_volume_24h is None:
        return rows
    return [r for r in rows if passes_gainer_display(r, min_quote_volume_24h)]


def _fetch_market_quotes_legacy(
    db: Any,
    *,
    market: str,
    tab: str,
    order_by: str,
    order_dir: str,
    limit: int,
    offset: int,
    search: str,
    min_quote_volume_24h: float | None,
    exchange: str = "binance",
) -> dict[str, Any]:
    with db.session() as conn:
        rows = db.list_market_snapshots(
            conn, market=market, order_by=order_by, exchange=exchange
        )
    items = [_row_to_quote(r) for r in rows]
    items = filter_rows_by_tab(items, tab)
    items = _apply_gainer_filter(
        items,
        order_by=order_by,
        min_quote_volume_24h=min_quote_volume_24h,
    )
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
    min_quote_volume_24h: float | None = None,
    exchange: str = "binance",
) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    exchange = (exchange or "binance").lower()

    if tab in _LEGACY_TABS or order_by in _LEGACY_ORDER:
        return _fetch_market_quotes_legacy(
            db,
            market=market,
            tab=tab,
            order_by=order_by,
            order_dir=order_dir,
            limit=limit,
            offset=offset,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
            exchange=exchange,
        )

    with db.session() as conn:
        total = db.count_market_snapshots_filtered(
            conn,
            market=market,
            tab=tab,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
            exchange=exchange,
        )
        rows = db.list_market_snapshots_paged(
            conn,
            market=market,
            tab=tab,
            order_by=order_by,
            order_dir=order_dir,
            limit=limit,
            offset=offset,
            search=search,
            min_quote_volume_24h=min_quote_volume_24h,
            exchange=exchange,
        )
    return {
        "items": [_row_to_quote(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def fetch_market_quotes_all(
    db: Any,
    *,
    market: str = "spot",
    order_by: str = "change_5m_pct",
    min_quote_volume_24h: float | None = None,
    exchange: str = "binance",
) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = db.list_market_snapshots(
            conn,
            market=market,
            order_by=order_by,
            exchange=exchange or "binance",
        )
    items = [_row_to_quote(r) for r in rows]
    return _apply_gainer_filter(
        items,
        order_by=order_by,
        min_quote_volume_24h=min_quote_volume_24h,
    )
