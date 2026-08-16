"""币安 Spot 手续费模型（模拟盘）。"""

from __future__ import annotations

from typing import Any


def spot_fee_rate(config: dict[str, Any]) -> float:
    """默认 0.1%（Binance Spot 基础 taker 费率）。"""
    return float(config.get("trading", {}).get("paper", {}).get("fee_rate", 0.001))


def buy_fill(cost_usdt: float, price: float, fee_rate: float) -> tuple[float, float]:
    """
    市价买入：手续费从获得的 base 资产扣除（Binance Spot 规则）。
    返回 (net_quantity, fee_usdt)。
    """
    if price <= 0 or cost_usdt <= 0:
        return 0.0, 0.0
    gross_qty = cost_usdt / price
    fee_qty = gross_qty * fee_rate
    net_qty = gross_qty - fee_qty
    fee_usdt = fee_qty * price
    return net_qty, fee_usdt


def sell_fill(quantity: float, price: float, fee_rate: float) -> tuple[float, float, float]:
    """
    市价卖出：手续费从获得的 USDT 扣除。
    返回 (gross_proceeds, net_proceeds, fee_usdt)。
    """
    gross = quantity * price
    fee_usdt = gross * fee_rate
    net = gross - fee_usdt
    return gross, net, fee_usdt


def unrealized_pnl(
    entry_cost_usdt: float,
    quantity: float,
    mark_price: float,
    fee_rate: float,
) -> tuple[float, float]:
    """未实现盈亏：按市价估算卖出并扣除手续费。"""
    _, net_proceeds, _ = sell_fill(quantity, mark_price, fee_rate)
    pnl_usdt = net_proceeds - entry_cost_usdt
    pnl_pct = (pnl_usdt / entry_cost_usdt * 100) if entry_cost_usdt else 0.0
    return pnl_usdt, pnl_pct


def realized_pnl(entry_cost_usdt: float, net_proceeds: float) -> tuple[float, float]:
    pnl_usdt = net_proceeds - entry_cost_usdt
    pnl_pct = (pnl_usdt / entry_cost_usdt * 100) if entry_cost_usdt else 0.0
    return pnl_usdt, pnl_pct
