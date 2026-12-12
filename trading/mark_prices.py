"""标记价解析 — 供 trading / api 共用，避免 trading → api 反向依赖。"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from binance.rest_client import BinanceRestClient


def snapshot_prices(
    conn: sqlite3.Connection, symbols: list[str], *, market: str = "spot"
) -> dict[str, float]:
    prices: dict[str, float] = {}
    for symbol in symbols:
        row = conn.execute(
            "SELECT price FROM market_snapshots WHERE symbol=? AND market=? AND exchange='binance' LIMIT 1",
            (symbol, market),
        ).fetchone()
        if row:
            prices[symbol] = float(row["price"])
    return prices


def resolve_mark_prices(
    conn: sqlite3.Connection,
    symbols: list[str],
    rest: "BinanceRestClient | None",
    fallbacks: dict[str, float],
    *,
    market: str = "spot",
) -> dict[str, float]:
    prices = snapshot_prices(conn, symbols, market=market)
    missing = [s for s in symbols if s not in prices]
    if missing and rest:
        if market == "usdt_m":
            for symbol, price in rest.get_futures_prices(missing).items():
                prices[symbol] = price
        else:
            for symbol, price in rest.get_spot_prices(missing).items():
                prices[symbol] = price
    for symbol in symbols:
        if symbol not in prices and symbol in fallbacks:
            prices[symbol] = fallbacks[symbol]
    return prices
