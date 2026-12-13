"""交易所持仓视图 — Demo/实盘 UI 以币安账户为准。"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

from trading.mark_prices import resolve_mark_prices
from binance.rest_client import BinanceRestClient
from trading.futures_fees import unrealized_pnl_futures
from trading.mode_util import is_exchange_execution

logger = logging.getLogger(__name__)

_MIN_SPOT_NOTIONAL = 1.0  # 保留兼容旧调用签名


def _synthetic_id(*parts: str) -> int:
    """稳定负 id，供前端 key / 区分本地仓。"""
    raw = "|".join(parts).encode()
    digest = hashlib.sha1(raw).hexdigest()[:8]
    return -int(digest, 16)


def _local_spot_by_symbol(conn: Any, run_id: str = "live") -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM positions WHERE status='open' AND run_id=? ORDER BY id",
        (run_id,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = dict(r)
        if str(d.get("market") or "spot") != "spot":
            continue
        sym = str(d.get("symbol") or "").upper()
        if sym and sym not in out:
            out[sym] = d
    return out


def _local_futures_by_key(conn: Any, run_id: str = "live") -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM positions WHERE status='open' AND run_id=? ORDER BY id",
        (run_id,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        d = dict(r)
        if str(d.get("market") or "") != "usdt_m":
            continue
        sym = str(d.get("symbol") or "").upper()
        side = str(d.get("position_side") or "LONG").upper()
        key = f"{sym}:{side}"
        if key not in out:
            out[key] = d
    return out


def list_exchange_open_positions(
    conn: Any,
    *,
    rest: BinanceRestClient | None,
    config: dict[str, Any] | None,
    market: str | None = None,
    run_id: str = "live",
    min_spot_notional: float = _MIN_SPOT_NOTIONAL,
) -> list[dict[str, Any]]:
    """返回与币安账户一致的开仓列表（仅 USDT-M positionRisk）。

    本地仓仅用于补 id / 开仓成本 / 入场时间；数量与是否展示以交易所为准。
    """
    del min_spot_notional  # 现货已停用
    if not is_exchange_execution(config):
        return []

    from trading.exchange_balances import fetch_futures_position_risk

    market_filter = market if market in ("spot", "usdt_m") else "usdt_m"
    now_iso = datetime.now(timezone.utc).isoformat()
    out: list[dict[str, Any]] = []

    if market_filter == "spot":
        return []

    if market_filter in (None, "usdt_m"):
        local_fut = _local_futures_by_key(conn, run_id=run_id)
        risks = fetch_futures_position_risk(config or {})
        if risks is None:
            risks = []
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
            qty = abs(amt)
            entry_price = float(row.get("entryPrice") or 0)
            mark = float(row.get("markPrice") or entry_price or 0)
            if mark <= 0:
                continue
            unrealized = float(row.get("unRealizedProfit") or 0)
            leverage = int(float(row.get("leverage") or 0) or 0) or None
            liq = row.get("liquidationPrice")
            try:
                liq_f = float(liq) if liq not in (None, "", "0") else None
            except (TypeError, ValueError):
                liq_f = None
            notional = qty * mark
            margin = float(row.get("isolatedMargin") or row.get("initialMargin") or 0)
            if margin <= 0 and leverage:
                margin = notional / leverage
            local = local_fut.get(f"{symbol}:{side}")
            pnl_usdt, pnl_pct = unrealized_pnl_futures(
                side=side,  # type: ignore[arg-type]
                entry_price=entry_price or mark,
                mark_price=mark,
                quantity=qty,
            )
            if abs(unrealized) > 0:
                pnl_usdt = unrealized
            pid = int(local["id"]) if local else _synthetic_id("fut", symbol, side)
            # 交易所 MIN_NOTIONAL 默认 5；低于此视为尘仓（展示用）
            try:
                min_notional = float(row.get("minNotional") or 5)
            except (TypeError, ValueError):
                min_notional = 5.0
            is_dust = notional + 1e-9 < min_notional
            out.append(
                {
                    "id": pid,
                    "symbol": symbol,
                    "market": "usdt_m",
                    "entry_price": entry_price or mark,
                    "entry_cost_usdt": round(margin or notional, 2),
                    "quantity": qty,
                    "peak_price": float(local["peak_price"]) if local else mark,
                    "trough_price": local.get("trough_price") if local else None,
                    "entry_time": local["entry_time"] if local else now_iso,
                    "status": "open",
                    "run_id": run_id,
                    "mark_price": mark,
                    "value_usdt": round(notional, 2),
                    "pnl_usdt": round(pnl_usdt, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "exchange_sourced": True,
                    "local_mirrored": bool(local),
                    "position_side": side,
                    "leverage": leverage,
                    "margin_type": str(row.get("marginType") or "").upper() or None,
                    "margin_usdt": round(margin, 2) if margin else None,
                    "liquidation_price": liq_f,
                    "is_dust": is_dust,
                    "funding_paid_usdt": (
                        float(local["funding_paid_usdt"])
                        if local and local.get("funding_paid_usdt") is not None
                        else None
                    ),
                }
            )

    out.sort(key=lambda p: float(p.get("value_usdt") or 0), reverse=True)
    return out
