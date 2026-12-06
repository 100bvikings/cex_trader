"""按交易所隔离的行情：tickers / klines。

各所行情优先读本地 market_snapshots（按 exchange 隔离落库）；
落库为空时回退公开 REST。symbol 仍用 BASEUSDT 形便于前端路由。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from exchanges.factory import build_market_clients
from exchanges.types import ExchangeId, MarketKind

logger = logging.getLogger(__name__)

_OKX_BAR = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "1h": "1H",
    "4h": "4H",
    "1d": "1D",
}
_BITGET_GRAN = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "1h": "1h",
    "4h": "4h",
    "1d": "1day",
}


def _kind(market: str) -> MarketKind:
    return MarketKind.USDT_M if market in ("usdt_m", "USDT_M") else MarketKind.SPOT


def _venue_id(venue: str | None) -> str:
    v = (venue or "binance").strip().lower()
    return "binance" if v in ("", "all") else v


def list_venue_quotes(
    config: dict[str, Any],
    *,
    venue: str | None,
    market: str = "spot",
    search: str = "",
    order_by: str = "change_24h_pct",
    order_dir: str = "desc",
    limit: int = 50,
    offset: int = 0,
    min_quote_volume_24h: float | None = None,
) -> dict[str, Any]:
    """返回 {items, total, venue, market}。"""
    vid = _venue_id(venue)
    kind = _kind(market)
    if vid == "binance":
        # 调用方应用 DB 路径；这里仅作兜底 live 拉取
        rows = _binance_live_quotes(config, kind)
    elif vid == "okx":
        rows = _okx_quotes(config, kind)
    elif vid == "bitget":
        rows = _bitget_quotes(config, kind)
    else:
        rows = []

    needle = (search or "").strip().upper()
    if needle:
        rows = [
            r
            for r in rows
            if needle in str(r.get("symbol", "")).upper()
            or needle in str(r.get("symbol", "")).upper().replace("USDT", "")
        ]
    if min_quote_volume_24h is not None and min_quote_volume_24h > 0:
        rows = [r for r in rows if float(r.get("quote_volume_24h") or 0) >= min_quote_volume_24h]

    reverse = order_dir != "asc"

    def sort_key(r: dict[str, Any]) -> Any:
        if order_by == "symbol":
            return str(r.get("symbol", ""))
        val = r.get(order_by)
        if val is None:
            return float("-inf") if reverse else float("inf")
        return val

    rows.sort(key=sort_key, reverse=reverse)
    total = len(rows)
    page = rows[offset : offset + limit] if limit else rows
    for r in page:
        r["exchange"] = vid
        r["venue"] = vid
    return {"items": page, "total": total, "venue": vid, "market": market, "limit": limit, "offset": offset}


def get_venue_klines(
    config: dict[str, Any],
    *,
    venue: str | None,
    symbol: str,
    interval: str = "5m",
    market: str = "spot",
    limit: int = 200,
) -> list[list[Any]]:
    """返回与币安类似的 kline 行: [open_time_ms, o, h, l, c, vol, ...]"""
    vid = _venue_id(venue)
    sym = symbol.upper()
    kind = _kind(market)
    if vid == "binance":
        return _binance_klines(config, sym, interval, kind, limit)
    if vid == "okx":
        return _okx_klines(config, sym, interval, kind, limit)
    if vid == "bitget":
        return _bitget_klines(config, sym, interval, kind, limit)
    return []


def get_venue_ticker(
    config: dict[str, Any],
    *,
    venue: str | None,
    symbol: str,
    market: str = "spot",
) -> dict[str, Any] | None:
    vid = _venue_id(venue)
    sym_u = symbol.upper()
    base = sym_u[:-4] if sym_u.endswith("USDT") else sym_u
    kind = _kind(market)
    quotes = list_venue_quotes(
        config, venue=vid, market=market, search=base, limit=5, offset=0
    )
    for row in quotes["items"]:
        if str(row.get("symbol", "")).upper() == symbol.upper() or str(row.get("symbol", "")).upper().startswith(
            base + "USDT"
        ):
            return {
                "symbol": row["symbol"],
                "price": float(row.get("price") or 0),
                "change_24h_pct": float(row.get("change_24h_pct") or 0),
                "open_24h": float(row.get("open_24h") or 0),
                "high_24h": float(row.get("high_24h") or 0),
                "low_24h": float(row.get("low_24h") or 0),
                "quote_volume_24h": float(row.get("quote_volume_24h") or 0),
                "exchange": vid,
            }
    # 精确拉单票
    clients = build_market_clients(config)
    try:
        eid = ExchangeId(vid)
    except ValueError:
        return None
    client = clients.get(eid)
    if not client:
        return None
    q = client.get_quote(kind, base)
    if not q:
        return None
    return {
        "symbol": f"{base}USDT",
        "price": q.last,
        "change_24h_pct": 0.0,
        "high_24h": 0.0,
        "low_24h": 0.0,
        "quote_volume_24h": 0.0,
        "exchange": vid,
    }


def _binance_live_quotes(config: dict[str, Any], kind: MarketKind) -> list[dict[str, Any]]:
    import httpx

    binance = config.get("binance") or {}
    if kind == MarketKind.SPOT:
        url = str(binance.get("spot_base_url") or "https://api.binance.com").rstrip("/")
        path = "/api/v3/ticker/24hr"
    else:
        url = str(binance.get("futures_base_url") or "https://fapi.binance.com").rstrip("/")
        path = "/fapi/v1/ticker/24hr"
    out: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=20.0) as c:
            resp = c.get(f"{url}{path}")
            resp.raise_for_status()
            rows = resp.json()
        for row in rows or []:
            sym = str(row.get("symbol") or "")
            if not sym.endswith("USDT"):
                continue
            out.append(
                {
                    "symbol": sym,
                    "market": kind.value,
                    "price": float(row.get("lastPrice") or 0),
                    "change_1m_pct": 0.0,
                    "change_5m_pct": 0.0,
                    "change_1h_pct": 0.0,
                    "change_24h_pct": float(row.get("priceChangePercent") or 0),
                    "quote_volume_24h": float(row.get("quoteVolume") or 0),
                    "open_24h": float(row.get("openPrice") or 0),
                    "high_24h": float(row.get("highPrice") or 0),
                    "low_24h": float(row.get("lowPrice") or 0),
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            )
    except Exception as exc:
        logger.warning("binance live quotes failed: %s", exc)
    return out


def _okx_quotes(config: dict[str, Any], kind: MarketKind) -> list[dict[str, Any]]:
    import httpx

    ocfg = (config.get("exchanges") or {}).get("okx") or {}
    base_url = str(ocfg.get("base_url") or "https://www.okx.com").rstrip("/")
    inst_type = "SWAP" if kind == MarketKind.USDT_M else "SPOT"
    out: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=20.0) as c:
            resp = c.get(
                f"{base_url}/api/v5/market/tickers",
                params={"instType": inst_type},
            )
            resp.raise_for_status()
            rows = resp.json().get("data") or []
        for row in rows:
            inst = str(row.get("instId") or "")
            if kind == MarketKind.SPOT:
                if not inst.endswith("-USDT"):
                    continue
                base = inst.split("-")[0].upper()
            else:
                if not inst.endswith("-USDT-SWAP"):
                    continue
                base = inst.split("-")[0].upper()
            last = float(row.get("last") or 0)
            open24 = float(row.get("open24h") or 0)
            chg = ((last / open24) - 1.0) * 100 if open24 > 0 else 0.0
            out.append(
                {
                    "symbol": f"{base}USDT",
                    "market": kind.value,
                    "price": last,
                    "change_1m_pct": 0.0,
                    "change_5m_pct": 0.0,
                    "change_1h_pct": 0.0,
                    "change_24h_pct": round(chg, 4),
                    "quote_volume_24h": float(row.get("volCcy24h") or row.get("vol24h") or 0),
                    "open_24h": open24,
                    "high_24h": float(row.get("high24h") or 0),
                    "low_24h": float(row.get("low24h") or 0),
                    "native_symbol": inst,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            )
    except Exception as exc:
        logger.warning("okx quotes failed: %s", exc)
    return out


def _bitget_quotes(config: dict[str, Any], kind: MarketKind) -> list[dict[str, Any]]:
    import httpx

    gcfg = (config.get("exchanges") or {}).get("bitget") or {}
    base_url = str(gcfg.get("base_url") or "https://api.bitget.com").rstrip("/")
    out: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=20.0) as c:
            if kind == MarketKind.SPOT:
                resp = c.get(f"{base_url}/api/v2/spot/market/tickers")
            else:
                resp = c.get(
                    f"{base_url}/api/v2/mix/market/tickers",
                    params={"productType": "USDT-FUTURES"},
                )
            resp.raise_for_status()
            rows = resp.json().get("data") or []
        for row in rows:
            sym = str(row.get("symbol") or "")
            # spot: BTCUSDT ; mix often BTCUSDT
            if "USDT" not in sym.upper():
                continue
            base = sym.upper().replace("USDT", "").replace("_", "")
            if not base:
                continue
            last = float(row.get("lastPr") or row.get("last") or 0)
            open24 = float(row.get("open") or row.get("openUtc") or 0)
            chg = float(row.get("change24h") or 0)
            if chg == 0 and open24 > 0 and last > 0:
                chg = ((last / open24) - 1.0) * 100
            # Bitget change24h sometimes ratio not pct
            if abs(chg) < 1 and open24 > 0:
                chg = chg * 100
            out.append(
                {
                    "symbol": f"{base}USDT",
                    "market": kind.value,
                    "price": last,
                    "change_1m_pct": 0.0,
                    "change_5m_pct": 0.0,
                    "change_1h_pct": 0.0,
                    "change_24h_pct": round(chg, 4),
                    "quote_volume_24h": float(
                        row.get("quoteVolume") or row.get("usdtVolume") or row.get("baseVolume") or 0
                    ),
                    "open_24h": open24,
                    "high_24h": float(row.get("high24h") or row.get("high") or 0),
                    "low_24h": float(row.get("low24h") or row.get("low") or 0),
                    "native_symbol": sym,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
            )
    except Exception as exc:
        logger.warning("bitget quotes failed: %s", exc)
    return out


def _binance_klines(
    config: dict[str, Any], symbol: str, interval: str, kind: MarketKind, limit: int
) -> list[list[Any]]:
    import httpx

    binance = config.get("binance") or {}
    if kind == MarketKind.SPOT:
        url = str(binance.get("spot_base_url") or "https://api.binance.com").rstrip("/")
        path = "/api/v3/klines"
    else:
        url = str(binance.get("futures_base_url") or "https://fapi.binance.com").rstrip("/")
        path = "/fapi/v1/klines"
    with httpx.Client(timeout=20.0) as c:
        resp = c.get(
            f"{url}{path}",
            params={"symbol": symbol.upper(), "interval": interval, "limit": limit},
        )
        resp.raise_for_status()
        return resp.json()


def _okx_klines(
    config: dict[str, Any], symbol: str, interval: str, kind: MarketKind, limit: int
) -> list[list[Any]]:
    import httpx

    ocfg = (config.get("exchanges") or {}).get("okx") or {}
    base_url = str(ocfg.get("base_url") or "https://www.okx.com").rstrip("/")
    base = symbol.upper().replace("USDT", "")
    inst = f"{base}-USDT-SWAP" if kind == MarketKind.USDT_M else f"{base}-USDT"
    bar = _OKX_BAR.get(interval, "5m")
    with httpx.Client(timeout=20.0) as c:
        resp = c.get(
            f"{base_url}/api/v5/market/candles",
            params={"instId": inst, "bar": bar, "limit": str(limit)},
        )
        resp.raise_for_status()
        rows = resp.json().get("data") or []
    # OKX: [ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm] newest first
    out: list[list[Any]] = []
    for row in reversed(rows):
        ts = int(row[0])
        out.append(
            [
                ts,
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                ts,
                row[6] if len(row) > 6 else 0,
                0,
                0,
                0,
            ]
        )
    return out


def _bitget_klines(
    config: dict[str, Any], symbol: str, interval: str, kind: MarketKind, limit: int
) -> list[list[Any]]:
    import httpx

    gcfg = (config.get("exchanges") or {}).get("bitget") or {}
    base_url = str(gcfg.get("base_url") or "https://api.bitget.com").rstrip("/")
    gran = _BITGET_GRAN.get(interval, "5min")
    sym = symbol.upper()
    with httpx.Client(timeout=20.0) as c:
        if kind == MarketKind.SPOT:
            resp = c.get(
                f"{base_url}/api/v2/spot/market/candles",
                params={"symbol": sym, "granularity": gran, "limit": str(limit)},
            )
        else:
            resp = c.get(
                f"{base_url}/api/v2/mix/market/candles",
                params={
                    "symbol": sym,
                    "productType": "USDT-FUTURES",
                    "granularity": gran,
                    "limit": str(limit),
                },
            )
        resp.raise_for_status()
        rows = resp.json().get("data") or []
    # Bitget often [ts, o, h, l, c, baseVol, quoteVol] ascending or desc
    out: list[list[Any]] = []
    parsed = []
    for row in rows:
        if isinstance(row, dict):
            ts = int(row.get("ts") or row.get("timestamp") or 0)
            o, h, l, c = row.get("open"), row.get("high"), row.get("low"), row.get("close")
            vol = row.get("baseVol") or row.get("volume") or 0
        else:
            ts = int(row[0])
            o, h, l, c, vol = row[1], row[2], row[3], row[4], row[5] if len(row) > 5 else 0
        parsed.append([ts, o, h, l, c, vol, ts, 0, 0, 0, 0])
    parsed.sort(key=lambda x: x[0])
    return parsed[-limit:]
