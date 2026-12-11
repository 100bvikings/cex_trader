"""全市场行情快照刷新 — REST 24h ticker + WS 滚动窗口短周期涨幅。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from core.rolling_window import RollingWindowStore


def attach_market_caps(
    rows: list[dict[str, Any]],
    caps: dict[str, float],
) -> None:
    from core.market_stats import lookup_market_cap

    for row in rows:
        cap = lookup_market_cap(row["symbol"], caps)
        if cap is not None:
            row["market_cap_usdt"] = cap


def build_market_snapshot_rows(
    tickers_24hr: list[dict[str, Any]],
    windows: RollingWindowStore,
    *,
    updated_at: datetime,
    market: str = "usdt_m",
    trading_symbols: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build snapshot rows for spot or usdt_m from 24h ticker payloads."""
    market_s = (market or "usdt_m").lower()
    rows: list[dict[str, Any]] = []
    for t in tickers_24hr:
        sym = str(t.get("symbol", ""))
        if not sym.endswith("USDT"):
            continue
        if trading_symbols is not None and sym not in trading_symbols:
            continue
        try:
            price = float(t.get("lastPrice") or 0)
            qvol = float(t.get("quoteVolume") or 0)
            chg_24h = float(t.get("priceChangePercent") or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue

        w = windows.try_get(sym)
        if w and len(w.points) >= 2:
            chg_1m = w.change_pct(60)
            chg_5m = w.change_pct(300)
            chg_1h = w.change_pct(3600)
        else:
            chg_1m = chg_5m = chg_1h = 0.0

        rows.append(
            {
                "symbol": sym,
                "market": market_s,
                "price": price,
                "change_1m_pct": round(chg_1m, 4),
                "change_5m_pct": round(chg_5m, 4),
                "change_1h_pct": round(chg_1h, 4),
                "change_24h_pct": round(chg_24h, 4),
                "quote_volume_24h": qvol,
                "updated_at": updated_at,
            }
        )
    return rows


def build_spot_snapshot_rows(
    tickers_24hr: list[dict[str, Any]],
    windows: RollingWindowStore,
    *,
    updated_at: datetime,
    trading_symbols: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Deprecated alias — prefer build_market_snapshot_rows(..., market='usdt_m')."""
    return build_market_snapshot_rows(
        tickers_24hr,
        windows,
        updated_at=updated_at,
        market="spot",
        trading_symbols=trading_symbols,
    )
