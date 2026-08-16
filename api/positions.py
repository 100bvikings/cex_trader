"""持仓手动平仓 API。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from api.portfolio import resolve_mark_prices
from binance.rest_client import BinanceRestClient


def _paper_executor(monitor_ref: Any):
    if monitor_ref is None or not hasattr(monitor_ref, "paper"):
        raise RuntimeError("Monitor not running")
    return monitor_ref.paper


def _trade_payload(rec: Any) -> dict[str, Any]:
    return {
        "trade_id": rec.id,
        "symbol": rec.symbol,
        "price": rec.price,
        "quantity": rec.quantity,
        "cost_usdt": round(rec.cost_usdt, 2),
        "pnl_usdt": round(rec.pnl_usdt or 0, 2),
        "pnl_pct": round(rec.pnl_pct or 0, 2),
        "order_no": rec.order_no,
        "balance_after": round(rec.balance_after, 2),
    }


def close_position_manual(
    db: Any,
    rest: BinanceRestClient,
    monitor_ref: Any,
    *,
    position_id: int,
    price_mode: str = "market",
    price: float | None = None,
    pct: float = 100.0,
) -> dict[str, Any]:
    paper = _paper_executor(monitor_ref)
    with db.session() as conn:
        row = db.get_position_by_id(conn, position_id)
        if not row or row["status"] != "open":
            raise ValueError("Position not found or already closed")
        symbol = str(row["symbol"])
        if price_mode == "market" or price is None:
            marks = resolve_mark_prices(
                conn,
                [symbol],
                rest,
                {symbol: float(row["entry_price"])},
            )
            sell_price = float(marks.get(symbol, row["entry_price"]))
        else:
            sell_price = float(price)
            if sell_price <= 0:
                raise ValueError("Invalid price")

        rec = paper.manual_close(conn, position_id, price=sell_price, pct=pct)
        if not rec:
            raise ValueError("Close failed")

    return {
        "ok": True,
        "position_id": position_id,
        "price_mode": price_mode,
        "price_used": sell_price,
        "pct": pct,
        "trade": _trade_payload(rec),
    }


def close_all_positions_manual(
    db: Any,
    rest: BinanceRestClient,
    monitor_ref: Any,
) -> dict[str, Any]:
    paper = _paper_executor(monitor_ref)
    with db.session() as conn:
        rows = db.get_open_positions(conn, run_id="live")
        if not rows:
            return {"ok": True, "closed": [], "failed": []}
        positions = [dict(r) for r in rows]
        symbols = sorted({p["symbol"] for p in positions})
        fallbacks = {p["symbol"]: float(p["entry_price"]) for p in positions}
        prices = resolve_mark_prices(conn, symbols, rest, fallbacks)

        now = datetime.now(timezone.utc)
        closed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []

        for pos in positions:
            sym = pos["symbol"]
            pid = int(pos["id"])
            sell_price = prices.get(sym)
            if not sell_price or sell_price <= 0:
                failed.append({"position_id": pid, "symbol": sym, "error": "no price"})
                continue
            rec = paper.manual_close(conn, pid, price=float(sell_price), pct=100.0, signal_time=now)
            if rec:
                closed.append(_trade_payload(rec))
            else:
                failed.append({"position_id": pid, "symbol": sym, "error": "close failed"})

    return {"ok": True, "closed": closed, "failed": failed}
