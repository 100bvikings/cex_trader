"""非币安所：只允许交易所实下，禁止本地 paper 开仓。"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from exchanges.types import ExchangeId, MarketKind

logger = logging.getLogger(__name__)


def spot_buy_size_usdt(config: dict[str, Any]) -> float:
    return float(
        (config.get("trading") or {}).get("paper", {}).get("fixed_usdt", 500) or 500
    )


def place_venue_spot_market_buy(
    traders: dict[Any, Any],
    *,
    venue: str,
    base: str,
    quote_usdt: float,
) -> dict[str, Any]:
    """在指定所下现货市价买单；失败抛错。不写本地仓位。"""
    try:
        ex_id = ExchangeId(str(venue).lower())
    except ValueError as exc:
        raise ValueError(f"unsupported venue {venue}") from exc
    client = traders.get(ex_id)
    if client is None:
        raise RuntimeError(f"no trading client for {venue}")
    if quote_usdt <= 0:
        raise ValueError("quote_usdt must be > 0")
    return client.place_market_buy(
        market=MarketKind.SPOT, base=base.upper(), quote_usdt=float(quote_usdt)
    )


def record_venue_fill_trade(
    db: Any,
    conn: Any,
    *,
    venue: str,
    symbol: str,
    price: float,
    cost_usdt: float,
    quantity: float,
    signal_time: datetime,
    alert_type: str,
    alert_level: str,
    score: float,
    score_breakdown: dict[str, Any] | None,
    exchange_order_id: str | None,
    run_id: str = "live",
    mode: str = "venue",
) -> tuple[int, str]:
    """只记成交流水，不 insert_position（持仓只认交易所）。"""
    from trading.order_no import make_order_no

    now = signal_time or datetime.now(timezone.utc)
    order_no = make_order_no("buy", symbol, now)
    trade_id = db.insert_trade(
        conn,
        {
            "mode": mode,
            "symbol": symbol.upper(),
            "market": "spot",
            "side": "buy",
            "price": float(price),
            "quantity": float(quantity),
            "cost_usdt": float(cost_usdt),
            "fee_usdt": 0.0,
            "alert_type": alert_type,
            "alert_level": alert_level,
            "score": score,
            "score_breakdown": score_breakdown or {},
            "signal_time": now.isoformat(),
            "position_id": None,
            "run_id": run_id,
            "order_no": order_no,
            "exchange_order_id": exchange_order_id,
            "exchange": str(venue).lower(),
        },
    )
    return int(trade_id), order_no


def extract_order_id(order_resp: dict[str, Any] | None) -> str | None:
    if not order_resp:
        return None
    data = order_resp.get("data")
    if isinstance(data, list) and data:
        row = data[0] if isinstance(data[0], dict) else {}
        for k in ("ordId", "orderId", "order_id", "id"):
            if row.get(k) is not None:
                return str(row.get(k))
    if isinstance(data, dict):
        for k in ("ordId", "orderId", "order_id", "id"):
            if data.get(k) is not None:
                return str(data.get(k))
    for k in ("ordId", "orderId", "order_id", "id"):
        if order_resp.get(k) is not None:
            return str(order_resp.get(k))
    return None


def new_client_oid(prefix: str = "v") -> str:
    return f"{prefix}{uuid.uuid4().hex[:24]}"
