"""从币安订单/成交回报解析真实手续费（现货 fills、合约 userTrades）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass
class SpotFillParse:
    avg_price: float
    gross_qty: float
    net_qty: float  # 扣除以 base 支付的手续费后的可持有数量
    fee_usdt: float  # 全部手续费折合 USDT（展示/统计）
    fee_cash_usdt: float  # 以 USDT/BNB 等非 base 支付的现金手续费（平仓盈亏再扣）
    quote_qty: float


@dataclass
class FuturesFillParse:
    avg_price: float
    qty: float
    fee_usdt: float
    raw_trades: list[dict[str, Any]]


def _base_asset(symbol: str) -> str:
    s = str(symbol or "").upper()
    if s.endswith("USDT"):
        return s[: -len("USDT")]
    if s.endswith("USDC"):
        return s[: -len("USDC")]
    if s.endswith("BUSD"):
        return s[: -len("BUSD")]
    return s


def commission_to_usdt(
    *,
    commission: float,
    commission_asset: str,
    symbol: str,
    fill_price: float,
    bnb_usdt: float | None = None,
) -> tuple[float, bool]:
    """折合 USDT。返回 (fee_usdt, is_cash_fee)。

    is_cash_fee=False 表示手续费以 base 扣除，已体现在净持仓数量里，平仓时勿再扣。
    """
    qty = abs(float(commission or 0))
    if qty <= 0:
        return 0.0, False
    asset = str(commission_asset or "").upper()
    base = _base_asset(symbol)
    if asset in ("USDT", "USDC", "BUSD", "FDUSD"):
        return qty, True
    if asset == base:
        px = float(fill_price or 0)
        return (qty * px if px > 0 else 0.0), False
    if asset == "BNB" and bnb_usdt and bnb_usdt > 0:
        return qty * float(bnb_usdt), True
    # 未知计价资产：尽量用成交价近似（仅当像报价）
    px = float(fill_price or 0)
    if px > 0 and asset and asset not in ("BNB",):
        logger.debug("Fee asset %s for %s valued at fill price", asset, symbol)
        return qty * px, True
    logger.info("Unable to value fee %s %s on %s; recorded as 0", qty, asset, symbol)
    return 0.0, True


def parse_spot_order_fills(
    order: dict[str, Any],
    *,
    bnb_usdt: float | None = None,
) -> SpotFillParse:
    """解析现货 FULL 回报的 fills[].commission*。"""
    symbol = str(order.get("symbol") or "")
    fills = list(order.get("fills") or [])
    if fills:
        gross = 0.0
        notional = 0.0
        fee_usdt = 0.0
        fee_cash = 0.0
        base_fee_qty = 0.0
        base = _base_asset(symbol)
        for f in fills:
            q = float(f.get("qty") or 0)
            p = float(f.get("price") or 0)
            gross += q
            notional += q * p
            c_qty = float(f.get("commission") or 0)
            c_asset = str(f.get("commissionAsset") or "")
            usdt, is_cash = commission_to_usdt(
                commission=c_qty,
                commission_asset=c_asset,
                symbol=symbol,
                fill_price=p,
                bnb_usdt=bnb_usdt,
            )
            fee_usdt += usdt
            if is_cash:
                fee_cash += usdt
            elif c_asset.upper() == base:
                base_fee_qty += abs(c_qty)
        avg = notional / gross if gross else 0.0
        quote = float(order.get("cummulativeQuoteQty") or notional)
        net = max(0.0, gross - base_fee_qty)
        return SpotFillParse(
            avg_price=avg,
            gross_qty=gross,
            net_qty=net,
            fee_usdt=fee_usdt,
            fee_cash_usdt=fee_cash,
            quote_qty=quote,
        )

    executed = float(order.get("executedQty") or 0)
    quote = float(order.get("cummulativeQuoteQty") or 0)
    avg = quote / executed if executed else 0.0
    return SpotFillParse(
        avg_price=avg,
        gross_qty=executed,
        net_qty=executed,
        fee_usdt=0.0,
        fee_cash_usdt=0.0,
        quote_qty=quote,
    )


def parse_futures_user_trades(
    trades: list[dict[str, Any]],
    *,
    symbol: str,
    fallback_avg: float = 0.0,
    fallback_qty: float = 0.0,
    bnb_usdt: float | None = None,
) -> FuturesFillParse:
    """聚合 /fapi/v1/userTrades 成交手续费。"""
    if not trades:
        return FuturesFillParse(
            avg_price=float(fallback_avg or 0),
            qty=float(fallback_qty or 0),
            fee_usdt=0.0,
            raw_trades=[],
        )
    qty = 0.0
    notional = 0.0
    fee = 0.0
    for t in trades:
        q = abs(float(t.get("qty") or 0))
        p = float(t.get("price") or 0)
        qty += q
        notional += q * p
        usdt, _ = commission_to_usdt(
            commission=float(t.get("commission") or 0),
            commission_asset=str(t.get("commissionAsset") or "USDT"),
            symbol=symbol,
            fill_price=p,
            bnb_usdt=bnb_usdt,
        )
        fee += usdt
    avg = notional / qty if qty else float(fallback_avg or 0)
    if qty <= 0:
        qty = float(fallback_qty or 0)
        avg = float(fallback_avg or avg)
    return FuturesFillParse(avg_price=avg, qty=qty, fee_usdt=fee, raw_trades=list(trades))


def parse_futures_order_with_trades(
    order: dict[str, Any],
    *,
    fetch_trades: Callable[[str, Any], list[dict[str, Any]]] | None = None,
    bnb_usdt: float | None = None,
) -> FuturesFillParse:
    """先读订单粗字段，再按 orderId 拉 userTrades 拿真实手续费。"""
    symbol = str(order.get("symbol") or "")
    qty = float(order.get("executedQty") or 0)
    avg = float(order.get("avgPrice") or 0)
    if avg <= 0 and qty > 0:
        cum = float(order.get("cumQuote") or 0)
        avg = cum / qty if qty else 0.0
    # 少数回报可能直接带 commission / cumCommission
    inline = float(order.get("cumCommission") or order.get("commission") or 0)
    order_id = order.get("orderId")
    trades: list[dict[str, Any]] = []
    if fetch_trades and symbol and order_id is not None:
        try:
            trades = list(fetch_trades(symbol, order_id) or [])
        except Exception as exc:
            logger.info("Fetch futures userTrades %s #%s failed: %s", symbol, order_id, exc)
    parsed = parse_futures_user_trades(
        trades,
        symbol=symbol,
        fallback_avg=avg,
        fallback_qty=qty,
        bnb_usdt=bnb_usdt,
    )
    if parsed.fee_usdt <= 0 and inline > 0:
        parsed.fee_usdt = abs(inline)
    if parsed.qty <= 0 and qty > 0:
        parsed.qty = qty
        parsed.avg_price = avg
    return parsed
