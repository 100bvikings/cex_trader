"""持仓手动平仓 API（现货 + USDT-M）。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from api.portfolio import resolve_mark_prices
from binance.rest_client import BinanceRestClient
from trading.mode_util import is_exchange_execution


def _paper_executor(monitor_ref: Any):
    if monitor_ref is None or not hasattr(monitor_ref, "paper"):
        raise RuntimeError("Monitor not running")
    return monitor_ref.paper


def _futures_executor(monitor_ref: Any):
    if monitor_ref is None or not hasattr(monitor_ref, "futures_paper"):
        raise RuntimeError("Futures paper executor not available")
    fut = monitor_ref.futures_paper
    if fut is None:
        raise RuntimeError("Futures paper executor not available")
    return fut


def _drop_position_memory(monitor_ref: Any, market: str, position_id: int) -> None:
    exe = _futures_executor(monitor_ref) if market == "usdt_m" else _paper_executor(monitor_ref)
    positions = getattr(exe, "_positions", None)
    if isinstance(positions, dict):
        positions.pop(int(position_id), None)
        strategy = getattr(exe, "_strategy", None)
        if strategy is not None and hasattr(strategy, "_positions"):
            strategy._positions = dict(positions)


def _spot_base_asset(symbol: str) -> str:
    sym = str(symbol or "").upper()
    if sym.endswith("USDT"):
        return sym[:-4]
    return sym


def _position_is_paper_orphan(conn: Any, pos: dict[str, Any]) -> bool:
    """无交易所订单号 / paper 开仓。"""
    if pos.get("exchange_order_id"):
        return False
    row = conn.execute(
        """SELECT mode, exchange_order_id FROM trade_records
           WHERE position_id=? AND side IN ('buy', 'open_long', 'open_short')
           ORDER BY id DESC LIMIT 1""",
        (int(pos["id"]),),
    ).fetchone()
    if row is None:
        return True
    mode = str(row["mode"] or "")
    if mode == "paper":
        return True
    if not row["exchange_order_id"]:
        return True
    return False


def _exchange_spot_qty(monitor_ref: Any, asset: str) -> float | None:
    try:
        spot = _paper_executor(monitor_ref)
        if not hasattr(spot, "get_account_balances"):
            return None
        bals = spot.get_account_balances() or {}
        return float(bals.get(asset, 0) or 0)
    except Exception:
        return None


def _exchange_futures_amt(monitor_ref: Any, symbol: str, side: str) -> float | None:
    """返回带符号仓位数量；读失败返回 None。"""
    try:
        fut = _futures_executor(monitor_ref)
        client = getattr(fut, "client", None)
        if client is None:
            return None
        data = client.request(
            "GET",
            "/fapi/v2/positionRisk",
            {"symbol": str(symbol).upper()},
            signed=True,
        )
        side_u = (side or "LONG").upper()
        rows = data if isinstance(data, list) else []
        for row in rows:
            pos_side = str(row.get("positionSide") or "BOTH").upper()
            amt = float(row.get("positionAmt") or 0)
            if pos_side == "BOTH":
                if side_u == "SHORT":
                    return abs(amt) if amt < 0 else 0.0
                return abs(amt) if amt > 0 else 0.0
            if pos_side == side_u:
                return abs(amt)
        return 0.0
    except Exception:
        return None


def _position_missing_on_exchange(monitor_ref: Any, pos: dict[str, Any]) -> bool:
    """本地有仓但交易所已无对应资产/仓位（常见于 Demo 重置后）。"""
    market = str(pos.get("market") or "spot")
    local_qty = abs(float(pos.get("quantity") or 0))
    if local_qty <= 0:
        return True
    if market == "usdt_m":
        side = str(pos.get("position_side") or "LONG")
        exch = _exchange_futures_amt(monitor_ref, str(pos["symbol"]), side)
        if exch is None:
            return False
        return exch < local_qty * 0.1
    asset = _spot_base_asset(str(pos["symbol"]))
    exch = _exchange_spot_qty(monitor_ref, asset)
    if exch is None:
        return False
    return exch < local_qty * 0.1


def _should_discard_stale_position(conn: Any, monitor_ref: Any, pos: dict[str, Any]) -> str | None:
    if _position_is_paper_orphan(conn, pos):
        return "paper_orphan"
    if _position_missing_on_exchange(monitor_ref, pos):
        return "missing_on_exchange"
    return None


def _discard_local_position(
    db: Any,
    monitor_ref: Any,
    conn: Any,
    pos: dict[str, Any],
    *,
    now: datetime,
    reason: str = "local_orphan",
) -> dict[str, Any]:
    pid = int(pos["id"])
    market = str(pos.get("market") or "spot")
    db.close_position(conn, pid, now)
    _drop_position_memory(monitor_ref, market, pid)
    return {
        "position_id": pid,
        "symbol": pos["symbol"],
        "market": market,
        "reason": reason,
    }


def _trade_payload(rec: Any) -> dict[str, Any]:
    return {
        "trade_id": rec.id,
        "symbol": rec.symbol,
        "side": rec.side,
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
    with db.session() as conn:
        row = db.get_position_by_id(conn, position_id)
        if not row or row["status"] != "open":
            raise ValueError("Position not found or already closed")
        market = str(row["market"] or "spot")
        symbol = str(row["symbol"])
        if price_mode == "market" or price is None:
            marks = resolve_mark_prices(
                conn,
                [symbol],
                rest,
                {symbol: float(row["entry_price"])},
                market=market if market in ("spot", "usdt_m") else "spot",
            )
            sell_price = float(marks.get(symbol, row["entry_price"]))
        else:
            sell_price = float(price)
            if sell_price <= 0:
                raise ValueError("Invalid price")

        if market == "usdt_m":
            fut = _futures_executor(monitor_ref)
            rec = fut.close_position(conn, position_id, price=sell_price, pct=pct)
        else:
            paper = _paper_executor(monitor_ref)
            rec = paper.manual_close(conn, position_id, price=sell_price, pct=pct)
        if not rec:
            raise ValueError("Close failed")

    return {
        "ok": True,
        "position_id": position_id,
        "market": market,
        "price_mode": price_mode,
        "price_used": sell_price,
        "pct": pct,
        "trade": _trade_payload(rec),
    }


def close_all_positions_manual(
    db: Any,
    rest: BinanceRestClient,
    monitor_ref: Any,
    *,
    market: str = "spot",
) -> dict[str, Any]:
    market = (market or "spot").lower()
    cfg = getattr(monitor_ref, "config", None) or {}
    exchange_mode = is_exchange_execution(cfg)
    with db.session() as conn:
        rows = db.get_open_positions(conn, run_id="live", market=market)
        if not rows:
            return {"ok": True, "market": market, "closed": [], "failed": [], "discarded": []}
        positions = [dict(r) for r in rows]
        symbols = sorted({p["symbol"] for p in positions})
        fallbacks = {p["symbol"]: float(p["entry_price"]) for p in positions}
        prices = resolve_mark_prices(
            conn, symbols, rest, fallbacks, market=market if market in ("spot", "usdt_m") else "spot"
        )

        now = datetime.now(timezone.utc)
        closed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        discarded: list[dict[str, Any]] = []

        if market == "usdt_m":
            fut = _futures_executor(monitor_ref)
            # 优先走 executor.close_all，保证内存仓同步
            records = fut.close_all(conn, prices, signal_time=now)
            closed = [_trade_payload(rec) for rec in records]
            closed_ids = {r.position_id for r in records}
            for pos in positions:
                if int(pos["id"]) in closed_ids:
                    continue
                reason = (
                    _should_discard_stale_position(conn, monitor_ref, pos)
                    if exchange_mode
                    else None
                )
                if reason:
                    discarded.append(
                        _discard_local_position(
                            db, monitor_ref, conn, pos, now=now, reason=reason
                        )
                    )
                else:
                    failed.append(
                        {
                            "position_id": int(pos["id"]),
                            "symbol": pos["symbol"],
                            "error": "no price" if pos["symbol"] not in prices else "close failed",
                        }
                    )
        else:
            paper = _paper_executor(monitor_ref)
            for pos in positions:
                sym = pos["symbol"]
                pid = int(pos["id"])
                reason = (
                    _should_discard_stale_position(conn, monitor_ref, pos)
                    if exchange_mode
                    else None
                )
                if reason:
                    discarded.append(
                        _discard_local_position(
                            db, monitor_ref, conn, pos, now=now, reason=reason
                        )
                    )
                    continue
                sell_price = prices.get(sym)
                if not sell_price or sell_price <= 0:
                    failed.append({"position_id": pid, "symbol": sym, "error": "no price"})
                    continue
                rec = paper.manual_close(
                    conn, pid, price=float(sell_price), pct=100.0, signal_time=now
                )
                if rec:
                    closed.append(_trade_payload(rec))
                    continue
                # 下单失败后再核对交易所；Demo 重置后常见
                reason2 = (
                    _should_discard_stale_position(conn, monitor_ref, pos)
                    if exchange_mode
                    else None
                )
                if reason2:
                    discarded.append(
                        _discard_local_position(
                            db, monitor_ref, conn, pos, now=now, reason=reason2
                        )
                    )
                else:
                    failed.append({"position_id": pid, "symbol": sym, "error": "close failed"})

    return {
        "ok": True,
        "market": market,
        "closed": closed,
        "failed": failed,
        "discarded": discarded,
    }


def purge_local_orphan_positions(
    db: Any,
    monitor_ref: Any,
    *,
    market: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """清理本地开仓：paper 残留、或交易所已无对应币/仓；force 则清空全部本地开仓记录。"""
    cfg = getattr(monitor_ref, "config", None) or {}
    if not is_exchange_execution(cfg):
        raise ValueError("仅币安模拟盘/实盘模式可清理本地残留仓")
    market_filter = market if market in ("spot", "usdt_m") else None
    now = datetime.now(timezone.utc)
    discarded: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    with db.session() as conn:
        rows = db.get_open_positions(conn, run_id="live", market=market_filter)
        for row in rows:
            pos = dict(row)
            if force:
                discarded.append(
                    _discard_local_position(
                        db, monitor_ref, conn, pos, now=now, reason="force"
                    )
                )
                continue
            reason = _should_discard_stale_position(conn, monitor_ref, pos)
            if reason:
                discarded.append(
                    _discard_local_position(
                        db, monitor_ref, conn, pos, now=now, reason=reason
                    )
                )
            else:
                kept.append(
                    {
                        "position_id": int(pos["id"]),
                        "symbol": pos["symbol"],
                        "market": str(pos.get("market") or "spot"),
                        "reason": "present_on_exchange",
                    }
                )
    return {
        "ok": True,
        "discarded": discarded,
        "kept": kept,
        "count": len(discarded),
        "force": force,
    }


def open_futures_manual(
    db: Any,
    rest: BinanceRestClient,
    monitor_ref: Any,
    *,
    symbol: str,
    side: str,
    margin_usdt: float | None = None,
    leverage: int | None = None,
    price_mode: str = "market",
    price: float | None = None,
) -> dict[str, Any]:
    fut = _futures_executor(monitor_ref)
    side_u = str(side).upper()
    if side_u not in ("LONG", "SHORT"):
        raise ValueError("side must be LONG or SHORT")
    symbol = symbol.upper().strip()
    if not symbol.endswith("USDT"):
        raise ValueError("symbol must be USDT-quoted")

    with db.session() as conn:
        if price_mode == "market" or price is None:
            marks = resolve_mark_prices(conn, [symbol], rest, {}, market="usdt_m")
            if symbol not in marks and rest:
                try:
                    marks[symbol] = rest.get_futures_mark_price(symbol)
                except Exception:
                    marks[symbol] = rest.get_futures_price(symbol)
            open_price = float(marks.get(symbol) or 0)
        else:
            open_price = float(price)
        if open_price <= 0:
            raise ValueError("Unable to resolve futures price")

        rec = fut.open_position(
            conn,
            symbol=symbol,
            side=side_u,  # type: ignore[arg-type]
            price=open_price,
            margin_usdt=margin_usdt,
            leverage=leverage,
        )
        if not rec:
            raise ValueError("Open failed (disabled, duplicate, or max positions)")

    return {
        "ok": True,
        "market": "usdt_m",
        "side": side_u,
        "price_used": open_price,
        "trade": _trade_payload(rec),
    }
