"""非币安所：用账户余额合成总览 holdings / 持仓列表。"""

from __future__ import annotations

import logging
from typing import Any

from trading.exchange_balances import USD_STABLE_ASSETS

logger = logging.getLogger(__name__)

# 粉尘：名义过小不进持仓列表
_MIN_SPOT_NOTIONAL = 1.0

# 合成持仓时排除的「非交易」资产标签
_CASH_LABELS = frozenset({"USDT-M"}) | USD_STABLE_ASSETS


def is_cash_asset(asset: str) -> bool:
    return str(asset or "").upper() in _CASH_LABELS


def _base_symbol(asset: str) -> str:
    a = str(asset or "").upper()
    if a in _CASH_LABELS:
        return a
    return f"{a}USDT"


def enrich_balance_rows(
    config: dict[str, Any],
    *,
    venue: str,
    balances: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """为每条余额补 price / value_usdt / symbol。稳定币 1:1；其它币拉所内 ticker。"""
    from api.venue_market import get_venue_ticker

    out: list[dict[str, Any]] = []
    for raw in balances or []:
        asset = str(raw.get("asset") or "").upper()
        if not asset:
            continue
        qty = float(raw.get("total") or 0)
        if qty <= 0:
            continue
        free = float(raw.get("free") or 0)
        locked = float(raw.get("locked") or 0)

        # 账户层若已带 USDT 估值（OKX eqUsd / Bitget usdValue）优先用
        preset = raw.get("value_usdt")
        if preset is not None:
            try:
                preset_v = float(preset)
            except (TypeError, ValueError):
                preset_v = None
        else:
            preset_v = None

        if is_cash_asset(asset):
            price = 1.0
            value = float(preset_v) if preset_v is not None and preset_v > 0 else qty
            symbol = asset
        else:
            symbol = _base_symbol(asset)
            price = 0.0
            if preset_v is not None and preset_v > 0 and qty > 0:
                value = preset_v
                price = value / qty
            else:
                ticker = get_venue_ticker(
                    config, venue=venue, symbol=symbol, market="spot"
                )
                price = float((ticker or {}).get("price") or 0)
                value = qty * price if price > 0 else 0.0

        out.append(
            {
                "asset": asset,
                "symbol": symbol,
                "quantity": qty,
                "free": free,
                "locked": locked,
                "price": price,
                "value_usdt": round(value, 2),
                "exchange": venue,
            }
        )
    return out


def build_venue_holdings(
    config: dict[str, Any],
    *,
    venue: str,
    account_row: dict[str, Any],
) -> dict[str, Any]:
    """总览用：带金额与权重的 holdings + 现金/权益拆分。"""
    balances = account_row.get("balances") or []
    rows = enrich_balance_rows(config, venue=venue, balances=balances)

    cash = 0.0
    positions_value = 0.0
    holdings: list[dict[str, Any]] = []
    for row in rows:
        asset = row["asset"]
        value = float(row["value_usdt"] or 0)
        if is_cash_asset(asset):
            cash += value
        else:
            # 无行情的粉尘跳过，避免右侧一堆 0% / $0
            if value <= 0:
                continue
            positions_value += value
        holdings.append(
            {
                "symbol": row["symbol"],
                "quantity": row["quantity"],
                "price": row["price"],
                "value_usdt": value,
                "weight_pct": 0.0,
                "exchange": venue,
            }
        )

    reported_equity = account_row.get("equity_usdt")
    try:
        reported = float(reported_equity) if reported_equity is not None else 0.0
    except (TypeError, ValueError):
        reported = 0.0
    valued_total = cash + positions_value
    # Bitget 等所 equity 可能只报了 USDT；有标价资产时用合计覆盖
    total = max(reported, valued_total)
    if total <= 0:
        total = valued_total

    # 权重按「已展示持仓合计」算，避免右侧百分比加总对不上进度条
    weight_base = valued_total if valued_total > 0 else total
    for h in holdings:
        h["weight_pct"] = (
            round(float(h["value_usdt"]) / weight_base * 100, 1) if weight_base else 0.0
        )

    holdings.sort(key=lambda h: float(h["value_usdt"]), reverse=True)

    fut = account_row.get("futures_usdt")
    try:
        fut_v = float(fut) if fut is not None else 0.0
    except (TypeError, ValueError):
        fut_v = 0.0

    return {
        "venue": venue,
        "cash_usdt": round(cash, 2),
        "total_usdt": round(total, 2),
        "positions_value_usdt": round(positions_value, 2),
        "wallets": {"spot": round(cash, 2), "usdt_m": round(fut_v, 2)},
        "spot_equity_usdt": round(cash + positions_value, 2),
        "futures_equity_usdt": round(fut_v, 2),
        "holdings": holdings,
        "connected": bool(account_row.get("connected")),
        "demo": bool(account_row.get("demo")),
        "error": account_row.get("error"),
    }


def build_venue_open_positions(
    config: dict[str, Any],
    *,
    venue: str,
    account_row: dict[str, Any],
    min_notional: float = _MIN_SPOT_NOTIONAL,
) -> list[dict[str, Any]]:
    """持仓页：非稳定币余额合成开仓视图（不含 USD/USDT 等现金）。"""
    balances = account_row.get("balances") or []
    rows = enrich_balance_rows(config, venue=venue, balances=balances)
    out: list[dict[str, Any]] = []
    pid = -1
    for row in rows:
        if is_cash_asset(row["asset"]):
            continue
        qty = float(row["quantity"] or 0)
        price = float(row["price"] or 0)
        value = float(row["value_usdt"] or 0)
        if qty <= 0 or price <= 0 or value < min_notional:
            continue
        out.append(
            {
                "id": pid,
                "symbol": row["symbol"],
                "market": "spot",
                "exchange": venue,
                "entry_price": price,
                "entry_cost_usdt": value,
                "quantity": qty,
                "free_quantity": float(row.get("free") or qty),
                "peak_price": price,
                "entry_time": "",
                "mark_price": price,
                "value_usdt": round(value, 2),
                "pnl_usdt": 0.0,
                "pnl_pct": 0.0,
                "exchange_sourced": True,
                "local_mirrored": False,
            }
        )
        pid -= 1
    return out
