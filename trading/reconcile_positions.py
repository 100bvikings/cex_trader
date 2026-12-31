"""把本地 open 仓对齐到币安账户：只保留交易所真实存在的仓。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from trading.mode_util import is_exchange_execution

logger = logging.getLogger(__name__)

_MIN_SPOT_NOTIONAL = 1.0


def spot_trading_enabled(config: dict[str, Any] | None) -> bool:
    """现货开仓是否启用。未配置时按已关闭处理，避免合约模式下把尘仓写回本地。"""
    cfg = config or {}
    live = ((cfg.get("trading") or {}).get("live") or {})
    if "spot_enabled" in live:
        return bool(live.get("spot_enabled"))
    spot = (cfg.get("markets") or {}).get("spot")
    if isinstance(spot, dict):
        return bool(spot.get("enabled", False))
    return False


def reconcile_local_positions_from_exchange(
    db: Any,
    config: dict[str, Any] | None,
    *,
    rest: Any | None = None,
    monitor_ref: Any | None = None,
    run_id: str = "live",
    min_spot_notional: float = _MIN_SPOT_NOTIONAL,
) -> dict[str, Any]:
    """对账结果：closed_orphans / updated / created。

    - 本地有、交易所无 → 直接 close 本地行（不写假卖单，避免污染报表）
    - 两边都有 → 数量/保证金按交易所更新
    - 交易所有、本地无 → 写入镜像仓（供巡仓），入口价用交易所 mark/entry
    """
    cfg = config or getattr(monitor_ref, "config", None) or {}
    if not is_exchange_execution(cfg):
        return {"ok": False, "skipped": True, "reason": "not_exchange_mode"}

    from trading.mark_prices import resolve_mark_prices
    from trading.exchange_balances import (
        fetch_futures_position_risk,
        fetch_spot_asset_balances,
    )

    now = datetime.now(timezone.utc)
    closed_orphans: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    created: list[dict[str, Any]] = []

    with db.session() as conn:
        local_rows = [
            dict(r) for r in db.get_open_positions(conn, run_id=run_id, exchange="binance")
        ]
        local_spot = {
            str(p["symbol"]).upper(): p
            for p in local_rows
            if str(p.get("market") or "spot") == "spot"
        }
        local_fut: dict[str, dict[str, Any]] = {}
        for p in local_rows:
            if str(p.get("market") or "") != "usdt_m":
                continue
            side = str(p.get("position_side") or "LONG").upper()
            local_fut[f"{str(p['symbol']).upper()}:{side}"] = p

        # --- Spot ---
        # 现货开仓关闭后，账户里剩下的币不能再写成持仓，否则启动清掉的尘仓会对账回来。
        spot_on = spot_trading_enabled(cfg)
        if not spot_on:
            for symbol, pos in list(local_spot.items()):
                pid = int(pos["id"])
                db.close_position(conn, pid, now)
                closed_orphans.append(
                    {"position_id": pid, "symbol": symbol, "market": "spot"}
                )
            local_spot.clear()
            assets = None
        else:
            assets = fetch_spot_asset_balances(cfg, include_usdt=False)
        exch_spot: dict[str, float] = {}
        if assets is not None:
            symbols = [f"{str(a['asset']).upper()}USDT" for a in assets if a.get("asset")]
            marks = (
                resolve_mark_prices(conn, symbols, rest, {}, market="spot")
                if symbols
                else {}
            )
            for row in assets:
                asset = str(row.get("asset") or "").upper()
                qty = float(row.get("total") or 0)
                if not asset or qty <= 0:
                    continue
                symbol = f"{asset}USDT"
                px = float(marks.get(symbol) or 0)
                if px > 0 and qty * px < min_spot_notional:
                    continue
                if px <= 0:
                    # 无行情时仍保留数量，避免误删
                    pass
                else:
                    exch_spot[symbol] = qty

            # 孤儿：本地有、交易所无（或粉尘）
            for symbol, pos in list(local_spot.items()):
                if symbol in exch_spot:
                    continue
                pid = int(pos["id"])
                db.close_position(conn, pid, now)
                closed_orphans.append(
                    {"position_id": pid, "symbol": symbol, "market": "spot"}
                )
                local_spot.pop(symbol, None)

            for symbol, qty in exch_spot.items():
                px = float(marks.get(symbol) or 0) or float(
                    (local_spot.get(symbol) or {}).get("entry_price") or 0
                )
                local = local_spot.get(symbol)
                if local:
                    local_qty = float(local.get("quantity") or 0)
                    if abs(local_qty - qty) / max(qty, 1e-12) > 0.001:
                        cost = float(local.get("entry_cost_usdt") or 0)
                        if local_qty > 0:
                            cost = cost * (qty / local_qty)
                        elif px > 0:
                            cost = qty * px
                        db.update_position_size(
                            conn, int(local["id"]), quantity=qty, entry_cost_usdt=cost
                        )
                        updated.append(
                            {
                                "position_id": int(local["id"]),
                                "symbol": symbol,
                                "market": "spot",
                                "quantity": qty,
                            }
                        )
                else:
                    if px <= 0:
                        continue
                    pid = db.insert_position(
                        conn,
                        {
                            "symbol": symbol,
                            "market": "spot",
                            "entry_price": px,
                            "entry_cost_usdt": qty * px,
                            "quantity": qty,
                            "peak_price": px,
                            "status": "open",
                            "entry_time": now.isoformat(),
                            "run_id": run_id,
                            "exchange": "binance",
                        },
                    )
                    created.append(
                        {
                            "position_id": pid,
                            "symbol": symbol,
                            "market": "spot",
                            "quantity": qty,
                        }
                    )
        elif spot_on:
            logger.warning("Spot reconcile skipped: account fetch failed")

        # --- Futures ---
        risks = fetch_futures_position_risk(cfg)
        exch_fut: dict[str, dict[str, Any]] = {}
        if risks is not None:
            for row in risks:
                symbol = str(row.get("symbol") or "").upper()
                amt = float(row.get("positionAmt") or 0)
                if not symbol or abs(amt) <= 0:
                    continue
                pos_side = str(row.get("positionSide") or "BOTH").upper()
                if pos_side == "BOTH":
                    side = "LONG" if amt > 0 else "SHORT"
                else:
                    side = pos_side
                key = f"{symbol}:{side}"
                exch_fut[key] = {
                    "symbol": symbol,
                    "side": side,
                    "quantity": abs(amt),
                    "entry_price": float(row.get("entryPrice") or 0),
                    "mark_price": float(row.get("markPrice") or 0),
                    "leverage": int(float(row.get("leverage") or 0) or 0) or None,
                    "margin_type": str(row.get("marginType") or "").upper() or None,
                    "margin_usdt": float(
                        row.get("isolatedMargin") or row.get("initialMargin") or 0
                    ),
                    "liquidation_price": float(row.get("liquidationPrice") or 0) or None,
                }

            for key, pos in list(local_fut.items()):
                if key in exch_fut:
                    continue
                pid = int(pos["id"])
                db.close_position(conn, pid, now)
                closed_orphans.append(
                    {
                        "position_id": pid,
                        "symbol": pos["symbol"],
                        "market": "usdt_m",
                        "position_side": pos.get("position_side"),
                    }
                )
                local_fut.pop(key, None)

            for key, ep in exch_fut.items():
                local = local_fut.get(key)
                qty = float(ep["quantity"])
                entry = float(ep["entry_price"] or ep["mark_price"] or 0)
                margin = float(ep["margin_usdt"] or 0)
                if margin <= 0 and entry > 0 and ep.get("leverage"):
                    margin = (qty * entry) / max(1, int(ep["leverage"]))
                if local:
                    local_qty = float(local.get("quantity") or 0)
                    if abs(local_qty - qty) / max(qty, 1e-12) > 0.001:
                        db.update_position_size(
                            conn,
                            int(local["id"]),
                            quantity=qty,
                            entry_cost_usdt=margin or float(local.get("entry_cost_usdt") or 0),
                        )
                        if hasattr(db, "update_position_futures_fields"):
                            db.update_position_futures_fields(
                                conn,
                                int(local["id"]),
                                margin_usdt=margin,
                                leverage=ep.get("leverage"),
                                liquidation_price=ep.get("liquidation_price"),
                            )
                        updated.append(
                            {
                                "position_id": int(local["id"]),
                                "symbol": ep["symbol"],
                                "market": "usdt_m",
                                "quantity": qty,
                            }
                        )
                else:
                    if entry <= 0:
                        continue
                    pid = db.insert_position(
                        conn,
                        {
                            "symbol": ep["symbol"],
                            "market": "usdt_m",
                            "entry_price": entry,
                            "entry_cost_usdt": margin or qty * entry,
                            "quantity": qty,
                            "peak_price": float(ep["mark_price"] or entry),
                            "trough_price": float(ep["mark_price"] or entry),
                            "status": "open",
                            "entry_time": now.isoformat(),
                            "run_id": run_id,
                            "position_side": ep["side"],
                            "leverage": ep.get("leverage"),
                            "margin_type": ep.get("margin_type") or "ISOLATED",
                            "margin_usdt": margin,
                            "liquidation_price": ep.get("liquidation_price"),
                            "exchange": "binance",
                        },
                    )
                    created.append(
                        {
                            "position_id": pid,
                            "symbol": ep["symbol"],
                            "market": "usdt_m",
                            "quantity": qty,
                            "position_side": ep["side"],
                        }
                    )
        else:
            logger.warning("Futures reconcile skipped: positionRisk fetch failed")

    # 刷新 monitor 内存仓
    if monitor_ref is not None:
        try:
            # PatrolService 把自身传进来时没有 paper/futures_paper，改用宿主
            host = monitor_ref
            if getattr(host, "futures_paper", None) is None and getattr(host, "paper", None) is None:
                host = getattr(monitor_ref, "_h", monitor_ref)
            with db.session() as conn:
                paper = getattr(host, "paper", None)
                fut = getattr(host, "futures_paper", None)
                if paper is not None and hasattr(paper, "restore_from_db"):
                    paper.restore_from_db(conn)
                if fut is not None and hasattr(fut, "restore_from_db"):
                    fut.restore_from_db(conn)
        except Exception as exc:
            logger.warning("Reconcile memory restore failed: %s", exc)

    result = {
        "ok": True,
        "closed_orphans": closed_orphans,
        "updated": updated,
        "created": created,
        "closed_count": len(closed_orphans),
        "updated_count": len(updated),
        "created_count": len(created),
    }
    if closed_orphans or updated or created:
        logger.info(
            "Exchange reconcile: closed=%s updated=%s created=%s",
            len(closed_orphans),
            len(updated),
            len(created),
        )
    return result
