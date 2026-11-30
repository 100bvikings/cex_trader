"""USDT-M 永续纸面盘：手续费、保证金、未实现盈亏、简易强平价。"""

from __future__ import annotations

from typing import Any, Literal

PositionSide = Literal["LONG", "SHORT"]


def futures_fee_rate(config: dict[str, Any], *, role: str = "taker") -> float:
    """纸面默认按 taker；可配置 maker/taker 分档。"""
    fut = config.get("trading", {}).get("futures_paper", {})
    if role == "maker" and fut.get("maker_fee_rate") is not None:
        return float(fut["maker_fee_rate"])
    if role == "taker" and fut.get("taker_fee_rate") is not None:
        return float(fut["taker_fee_rate"])
    return float(fut.get("fee_rate", 0.0004))


def default_leverage(config: dict[str, Any]) -> int:
    fut = config.get("trading", {}).get("futures_paper", {})
    return max(1, int(fut.get("default_leverage", 5)))


def maintenance_margin_rate(config: dict[str, Any]) -> float:
    fut = config.get("trading", {}).get("futures_paper", {})
    return float(fut.get("maintenance_margin_rate", 0.004))


def notional_usdt(quantity: float, price: float) -> float:
    return abs(float(quantity) * float(price))


def initial_margin(notional: float, leverage: int) -> float:
    lev = max(1, int(leverage))
    return float(notional) / lev


def fee_on_notional(notional: float, fee_rate: float) -> float:
    return abs(float(notional)) * float(fee_rate)


def unrealized_pnl_futures(
    *,
    side: PositionSide,
    entry_price: float,
    mark_price: float,
    quantity: float,
) -> tuple[float, float]:
    """返回 (pnl_usdt, pnl_pct_on_margin_notional)。pnl_pct 相对名义本金。"""
    qty = abs(float(quantity))
    entry = float(entry_price)
    mark = float(mark_price)
    if entry <= 0 or qty <= 0:
        return 0.0, 0.0
    if side == "LONG":
        pnl = (mark - entry) * qty
    else:
        pnl = (entry - mark) * qty
    notional = entry * qty
    pct = (pnl / notional * 100) if notional else 0.0
    return pnl, pct


def estimate_liquidation_price(
    *,
    side: PositionSide,
    entry_price: float,
    leverage: int,
    mmr: float,
) -> float:
    """逐仓近似强平价（忽略资金费与手续费累积）。"""
    entry = float(entry_price)
    lev = max(1, int(leverage))
    # 多头：价格下跌至保证金耗尽；空头对称
    # 简化：liq = entry * (1 ± (1/lev - mmr))
    buffer = max(0.0, 1.0 / lev - float(mmr))
    if side == "LONG":
        return max(0.0, entry * (1.0 - buffer))
    return entry * (1.0 + buffer)


def close_realized_pnl(
    *,
    side: PositionSide,
    entry_price: float,
    exit_price: float,
    quantity: float,
    fee_open_usdt: float,
    fee_close_usdt: float,
) -> tuple[float, float]:
    """已实现盈亏（含双边手续费）。pnl_pct 相对开仓名义。"""
    qty = abs(float(quantity))
    entry = float(entry_price)
    exit_p = float(exit_price)
    if side == "LONG":
        gross = (exit_p - entry) * qty
    else:
        gross = (entry - exit_p) * qty
    pnl = gross - float(fee_open_usdt) - float(fee_close_usdt)
    notional = entry * qty
    pct = (pnl / notional * 100) if notional else 0.0
    return pnl, pct
