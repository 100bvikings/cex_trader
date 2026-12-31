"""持仓手动平仓 API（现货 + USDT-M）— 仅向交易所下单，不强制清本地。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from trading.mark_prices import resolve_mark_prices
from binance.rest_client import BinanceRestClient
from notifier.telegram import notify_trade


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


def _notify_trade_rec(
    monitor_ref: Any,
    *,
    action: str,
    market: str,
    side: str,
    rec: Any,
    alert_type: str = "",
    reason: str = "",
) -> None:
    cfg = getattr(monitor_ref, "config", None) if monitor_ref is not None else None
    if not isinstance(cfg, dict):
        return
    notify_trade(
        cfg,
        action=action,
        symbol=str(rec.symbol),
        market=market,
        side=side,
        price=float(rec.price),
        cost_usdt=float(rec.cost_usdt) if rec.cost_usdt is not None else None,
        pnl_pct=float(rec.pnl_pct) if rec.pnl_pct is not None else None,
        pnl_usdt=float(rec.pnl_usdt) if rec.pnl_usdt is not None else None,
        balance=float(rec.balance_after) if rec.balance_after is not None else None,
        alert_type=alert_type,
        reason=reason,
        order_no=rec.order_no,
    )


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
    # 合成负 id：按交易所仓平仓（无本地镜像）
    if int(position_id) < 0:
        raise ValueError("exchange-only position: use close-exchange with symbol")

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
            close_side = str(row["position_side"] or "LONG")
        else:
            paper = _paper_executor(monitor_ref)
            rec = paper.manual_close(conn, position_id, price=sell_price, pct=pct)
            close_side = "SELL"
        if not rec:
            raise ValueError("Close failed")

    _notify_trade_rec(
        monitor_ref,
        action="close",
        market=market if market in ("spot", "usdt_m") else "spot",
        side=close_side,
        rec=rec,
        alert_type="MANUAL_CLOSE",
    )
    return {
        "ok": True,
        "position_id": position_id,
        "market": market,
        "price_mode": price_mode,
        "price_used": sell_price,
        "pct": pct,
        "trade": _trade_payload(rec),
    }


def close_exchange_position_manual(
    db: Any,
    rest: BinanceRestClient,
    monitor_ref: Any,
    *,
    market: str,
    symbol: str,
    position_side: str | None = None,
    pct: float = 100.0,
) -> dict[str, Any]:
    """按交易所符号平仓（无本地 id / 合成负 id 时用）。"""
    market = (market or "spot").lower()
    symbol = str(symbol or "").upper().strip()
    if market not in ("spot", "usdt_m") or not symbol:
        raise ValueError("market and symbol required")
    pct_clamped = max(1.0, min(100.0, float(pct)))
    now = datetime.now(timezone.utc)

    with db.session() as conn:
        if market == "spot":
            paper = _paper_executor(monitor_ref)
            row = conn.execute(
                """SELECT id FROM positions
                   WHERE status='open' AND run_id='live' AND symbol=?
                     AND (market IS NULL OR market='' OR market='spot')
                   ORDER BY id LIMIT 1""",
                (symbol,),
            ).fetchone()
            marks = resolve_mark_prices(conn, [symbol], rest, {}, market="spot")
            sell_price = float(marks.get(symbol) or 0) or 1.0
            if row:
                rec = paper.manual_close(
                    conn, int(row["id"]), price=sell_price, pct=pct_clamped, signal_time=now
                )
                if not rec:
                    raise ValueError("Close failed")
                _notify_trade_rec(
                    monitor_ref,
                    action="close",
                    market="spot",
                    side="SELL",
                    rec=rec,
                    alert_type="MANUAL_CLOSE",
                )
                return {
                    "ok": True,
                    "position_id": int(row["id"]),
                    "market": market,
                    "symbol": symbol,
                    "pct": pct_clamped,
                    "trade": _trade_payload(rec),
                }
            if not hasattr(paper, "sell_exchange_asset"):
                raise ValueError("Spot executor cannot sell exchange asset")
            rec = paper.sell_exchange_asset(
                conn, symbol=symbol, pct=pct_clamped, signal_time=now
            )
            if not rec:
                raise ValueError("Close failed")
            _notify_trade_rec(
                monitor_ref,
                action="close",
                market="spot",
                side="SELL",
                rec=rec,
                alert_type="MANUAL_CLOSE",
            )
            return {
                "ok": True,
                "position_id": None,
                "market": market,
                "symbol": symbol,
                "pct": pct_clamped,
                "trade": _trade_payload(rec),
            }

        fut = _futures_executor(monitor_ref)
        side = (position_side or "LONG").upper()
        if side not in ("LONG", "SHORT"):
            side = "LONG"
        row = conn.execute(
            """SELECT id, position_side FROM positions
               WHERE status='open' AND run_id='live' AND market='usdt_m' AND symbol=?
               ORDER BY id""",
            (symbol,),
        ).fetchall()
        matched = None
        for r in row:
            ps = str(r["position_side"] or "LONG").upper()
            if ps == side:
                matched = r
                break
        marks = resolve_mark_prices(conn, [symbol], rest, {}, market="usdt_m")
        sell_price = float(marks.get(symbol) or 0)
        if sell_price <= 0 and rest:
            try:
                sell_price = float(rest.get_futures_mark_price(symbol))
            except Exception:
                sell_price = 0.0
        if sell_price <= 0:
            raise ValueError("no price")
        if matched:
            rec = fut.close_position(
                conn, int(matched["id"]), price=sell_price, pct=pct_clamped, signal_time=now
            )
            if not rec:
                raise ValueError("Close failed")
            _notify_trade_rec(
                monitor_ref,
                action="close",
                market="usdt_m",
                side=side,
                rec=rec,
                alert_type="MANUAL_CLOSE",
            )
            return {
                "ok": True,
                "position_id": int(matched["id"]),
                "market": market,
                "symbol": symbol,
                "pct": pct_clamped,
                "trade": _trade_payload(rec),
            }
        if not hasattr(fut, "close_exchange_position"):
            raise ValueError("Futures executor cannot close exchange-only position")
        rec = fut.close_exchange_position(
            conn,
            symbol=symbol,
            side=side,
            price=sell_price,
            pct=pct_clamped,
            signal_time=now,
        )
        if not rec:
            raise ValueError("Close failed")
        _notify_trade_rec(
            monitor_ref,
            action="close",
            market="usdt_m",
            side=side,
            rec=rec,
            alert_type="MANUAL_CLOSE",
        )
        return {
            "ok": True,
            "position_id": None,
            "market": market,
            "symbol": symbol,
            "pct": pct_clamped,
            "trade": _trade_payload(rec),
        }


def close_all_positions_manual(
    db: Any,
    rest: BinanceRestClient,
    monitor_ref: Any,
    *,
    market: str = "spot",
) -> dict[str, Any]:
    """一键平仓：向币安下市价平仓单。

    现货还会把账户里仍有 free 余额、但本地已无仓位的币一并卖掉
   （补上「只清本地、没在交易所卖」留下的敞口）。
    """
    market = (market or "spot").lower()
    with db.session() as conn:
        rows = db.get_open_positions(conn, run_id="live", market=market)
        positions = [dict(r) for r in rows]
        now = datetime.now(timezone.utc)
        closed: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []

        if market == "usdt_m":
            symbols = sorted({p["symbol"] for p in positions})
            fallbacks = {p["symbol"]: float(p["entry_price"]) for p in positions}
            prices = resolve_mark_prices(conn, symbols, rest, fallbacks, market="usdt_m")
            fut = _futures_executor(monitor_ref)
            records = fut.close_all(conn, prices, signal_time=now)
            closed = [_trade_payload(rec) for rec in records]
            for rec in records:
                side = "SELL"
                for pos in positions:
                    if pos.get("id") == rec.position_id:
                        side = str(pos.get("position_side") or "LONG")
                        break
                _notify_trade_rec(
                    monitor_ref,
                    action="close",
                    market="usdt_m",
                    side=side,
                    rec=rec,
                    alert_type="CLOSE_ALL",
                )
            still_open = {
                int(r["id"])
                for r in db.get_open_positions(conn, run_id="live", market="usdt_m")
            }
            closed_ids = {
                int(r.position_id)
                for r in records
                if r.position_id is not None and int(r.position_id) not in still_open
            }
            closed = [
                _trade_payload(rec)
                for rec in records
                if rec.position_id is None or int(rec.position_id) in closed_ids
            ]
            for pos in positions:
                pid = int(pos["id"])
                if pid not in still_open:
                    continue
                failed.append(
                    {
                        "position_id": pid,
                        "symbol": pos["symbol"],
                        "error": (
                            "no price"
                            if pos["symbol"] not in prices
                            else (
                                "close incomplete"
                                if any(r.position_id == pid for r in records)
                                else "close failed"
                            )
                        ),
                    }
                )
        else:
            paper = _paper_executor(monitor_ref)
            sold_symbols: set[str] = set()
            if positions:
                symbols = sorted({p["symbol"] for p in positions})
                fallbacks = {p["symbol"]: float(p["entry_price"]) for p in positions}
                prices = resolve_mark_prices(conn, symbols, rest, fallbacks, market="spot")
                for pos in positions:
                    sym = pos["symbol"]
                    pid = int(pos["id"])
                    sell_price = prices.get(sym)
                    if not sell_price or sell_price <= 0:
                        failed.append(
                            {"position_id": pid, "symbol": sym, "error": "no price"}
                        )
                        continue
                    rec = paper.manual_close(
                        conn, pid, price=float(sell_price), pct=100.0, signal_time=now
                    )
                    if rec:
                        closed.append(_trade_payload(rec))
                        sold_symbols.add(str(sym).upper())
                        _notify_trade_rec(
                            monitor_ref,
                            action="close",
                            market="spot",
                            side="SELL",
                            rec=rec,
                            alert_type="CLOSE_ALL",
                        )
                    else:
                        failed.append(
                            {"position_id": pid, "symbol": sym, "error": "close failed"}
                        )

            # 本地无仓 / 漏仓：直接按交易所 free 余额市价清仓
            if hasattr(paper, "liquidate_exchange_free_assets"):
                extra, extra_failed = paper.liquidate_exchange_free_assets(
                    conn,
                    signal_time=now,
                    skip_symbols=sold_symbols,
                )
                for rec in extra:
                    closed.append(_trade_payload(rec))
                    _notify_trade_rec(
                        monitor_ref,
                        action="close",
                        market="spot",
                        side="SELL",
                        rec=rec,
                        alert_type="CLOSE_ALL",
                    )
                failed.extend(extra_failed)

    return {
        "ok": True,
        "market": market,
        "closed": closed,
        "failed": failed,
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

    # TradFi 股票：手动开仓也受 enabled / 仓位上限约束
    try:
        from core.tradfi_stocks import (
            count_open_stock_positions,
            is_stock_perp,
            stock_open_gate,
        )

        if is_stock_perp(symbol):
            cfg = getattr(monitor_ref, "config", None) or {}
            open_n = None
            try:
                open_n = count_open_stock_positions(fut.get_open_positions())
            except Exception:
                open_n = None
            ok, reason, stock_mult = stock_open_gate(
                symbol,
                config=cfg,
                alert_type="MANUAL_OPEN",
                open_stock_count=open_n,
            )
            if not ok:
                raise ValueError(reason)
            if margin_usdt is None and stock_mult and abs(float(stock_mult) - 1.0) > 1e-9:
                base = float(
                    getattr(fut, "fixed_margin_usdt", 0)
                    or ((cfg.get("trading") or {}).get("futures_paper") or {}).get(
                        "fixed_margin_usdt", 100
                    )
                )
                margin_usdt = base * float(stock_mult)
    except ValueError:
        raise
    except Exception:
        pass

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

    _notify_trade_rec(
        monitor_ref,
        action="open",
        market="usdt_m",
        side=side_u,
        rec=rec,
        alert_type="MANUAL_OPEN",
    )
    return {
        "ok": True,
        "market": "usdt_m",
        "side": side_u,
        "price_used": open_price,
        "trade": _trade_payload(rec),
    }
