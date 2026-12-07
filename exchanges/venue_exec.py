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
    """在指定所下现货市价买单；失败抛错。不写本地仓位。

    返回体可含 fill={status,price,quantity,cost_usdt}（Bitget 等会确认成交后才返回）。
    """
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


def place_venue_spot_market_sell(
    traders: dict[Any, Any],
    *,
    venue: str,
    base: str,
    quantity: float,
) -> dict[str, Any]:
    """在指定所下现货市价卖单（按 base 数量）。"""
    try:
        ex_id = ExchangeId(str(venue).lower())
    except ValueError as exc:
        raise ValueError(f"unsupported venue {venue}") from exc
    client = traders.get(ex_id)
    if client is None:
        raise RuntimeError(f"no trading client for {venue}")
    fn = getattr(client, "place_market_sell", None)
    if not callable(fn):
        raise RuntimeError(f"{venue} spot market sell not supported")
    if float(quantity or 0) <= 0:
        raise ValueError("quantity must be > 0")
    return fn(market=MarketKind.SPOT, base=base.upper(), quantity=float(quantity))


def place_venue_futures_market_open(
    traders: dict[Any, Any],
    *,
    venue: str,
    base: str,
    side: str,
    margin_usdt: float,
    leverage: int = 5,
    price: float = 0.0,
) -> dict[str, Any]:
    """OKX/Bitget 合约市价开仓；不写本地仓位。需 client.place_futures_market_open。"""
    try:
        ex_id = ExchangeId(str(venue).lower())
    except ValueError as exc:
        raise ValueError(f"unsupported venue {venue}") from exc
    client = traders.get(ex_id)
    if client is None:
        raise RuntimeError(f"no trading client for {venue}")
    fn = getattr(client, "place_futures_market_open", None)
    if not callable(fn):
        raise RuntimeError(f"{venue} futures open not supported")
    return fn(
        base=base.upper(),
        side=str(side).upper(),
        margin_usdt=float(margin_usdt),
        leverage=int(leverage),
        price=float(price or 0),
    )


def place_venue_futures_market_close(
    traders: dict[Any, Any],
    *,
    venue: str,
    base: str,
    side: str,
    size: float,
    mgn_mode: str = "isolated",
) -> dict[str, Any]:
    """OKX/Bitget 合约市价平仓；size 为所内原生单位（OKX 张 / Bitget 标的数量）。"""
    try:
        ex_id = ExchangeId(str(venue).lower())
    except ValueError as exc:
        raise ValueError(f"unsupported venue {venue}") from exc
    client = traders.get(ex_id)
    if client is None:
        raise RuntimeError(f"no trading client for {venue}")
    fn = getattr(client, "place_futures_market_close", None)
    if not callable(fn):
        raise RuntimeError(f"{venue} futures close not supported")
    if float(size or 0) <= 0:
        raise ValueError("size must be > 0")
    return fn(
        base=base.upper(),
        side=str(side).upper(),
        size=float(size),
        mgn_mode=str(mgn_mode or "isolated"),
    )


def list_venue_futures_positions(
    traders: dict[Any, Any],
    *,
    venue: str,
) -> list[dict[str, Any]]:
    try:
        ex_id = ExchangeId(str(venue).lower())
    except ValueError as exc:
        raise ValueError(f"unsupported venue {venue}") from exc
    client = traders.get(ex_id)
    if client is None:
        raise RuntimeError(f"no trading client for {venue}")
    fn = getattr(client, "list_futures_positions", None)
    if not callable(fn):
        raise RuntimeError(f"{venue} futures positions not supported")
    rows = fn()
    return list(rows or [])


def record_venue_futures_trade(
    db: Any,
    conn: Any,
    *,
    venue: str,
    symbol: str,
    side: str,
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
    action: str = "open",
) -> tuple[int, str]:
    """合约所内开/平仓流水；不 insert_position。"""
    from trading.order_no import make_order_no

    if float(quantity or 0) <= 0 or float(cost_usdt or 0) <= 0:
        raise ValueError("refuse to record venue futures trade without fill")
    side_u = str(side).upper()
    act = str(action or "open").lower()
    if act == "close":
        trade_side = "close_long" if side_u == "LONG" else "close_short"
    else:
        trade_side = "open_long" if side_u == "LONG" else "open_short"
    now = signal_time or datetime.now(timezone.utc)
    order_no = make_order_no(trade_side, symbol, now)
    trade_id = db.insert_trade(
        conn,
        {
            "mode": mode,
            "symbol": symbol.upper(),
            "market": "usdt_m",
            "side": trade_side,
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


def extract_venue_buy_fill(
    order_resp: dict[str, Any] | None,
    *,
    fallback_price: float,
    fallback_quote: float,
) -> dict[str, Any]:
    """统一解析所内买单成交；无真实成交量则 quantity=0。"""
    oid = extract_order_id(order_resp)
    fill = (order_resp or {}).get("fill") if isinstance(order_resp, dict) else None
    if isinstance(fill, dict) and fill:
        qty = float(fill.get("quantity") or 0)
        px = float(fill.get("price") or 0)
        cost = float(fill.get("cost_usdt") or 0)
        status = str(fill.get("status") or "")
        if px <= 0:
            px = float(fallback_price or 0)
        if cost <= 0 and fallback_quote > 0 and qty > 0:
            cost = float(fallback_quote)
        if qty <= 0 and px > 0 and cost > 0:
            qty = cost / px
        return {
            "order_id": str(fill.get("order_id") or oid or ""),
            "status": status,
            "price": px,
            "quantity": qty,
            "cost_usdt": cost if cost > 0 else float(fallback_quote or 0),
        }

    # 兼容仅返回下单回执、无 fill 的所（如旧 OKX）：用信号价估算，调用方应再确认
    px = float(fallback_price or 0)
    cost = float(fallback_quote or 0)
    qty = (cost / px) if px > 0 and cost > 0 else 0.0
    return {
        "order_id": oid or "",
        "status": "assumed",
        "price": px,
        "quantity": qty,
        "cost_usdt": cost,
    }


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
    side: str = "buy",
) -> tuple[int, str]:
    """只记成交流水，不 insert_position（持仓只认交易所）。"""
    from trading.order_no import make_order_no

    if float(quantity or 0) <= 0 or float(cost_usdt or 0) <= 0:
        raise ValueError("refuse to record venue trade without fill quantity/cost")

    side_l = str(side or "buy").lower()
    if side_l not in ("buy", "sell"):
        side_l = "buy"
    now = signal_time or datetime.now(timezone.utc)
    order_no = make_order_no(side_l, symbol, now)
    trade_id = db.insert_trade(
        conn,
        {
            "mode": mode,
            "symbol": symbol.upper(),
            "market": "spot",
            "side": side_l,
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
    fill = order_resp.get("fill")
    if isinstance(fill, dict) and fill.get("order_id"):
        return str(fill.get("order_id"))
    return None


def new_client_oid(prefix: str = "v") -> str:
    return f"{prefix}{uuid.uuid4().hex[:24]}"
