"""USDT-M 资金费率结算（纸面盘）。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

PositionSide = Literal["LONG", "SHORT"]


def funding_payment_usdt(
    *,
    side: PositionSide,
    quantity: float,
    mark_price: float,
    funding_rate: float,
) -> float:
    """返回仓位应付资金费（正数=从钱包扣，负数=钱包入账）。

    币安约定：funding_rate > 0 时多头付给空头；< 0 时空头付给多头。
    payment = position_notional * funding_rate，多头符号为正仓名义。
    """
    qty = abs(float(quantity))
    mark = float(mark_price)
    rate = float(funding_rate)
    notional = qty * mark
    if side == "LONG":
        return notional * rate
    return -notional * rate


def next_standard_funding_time(now: datetime | None = None) -> datetime:
    """UTC 00:00 / 08:00 / 16:00 下一档资金费时间（标准 8h）。"""
    ts = now or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    hour = ts.hour
    # 档位
    slots = [0, 8, 16]
    for h in slots:
        candidate = ts.replace(hour=h, minute=0, second=0, microsecond=0)
        if candidate > ts:
            return candidate
    # 次日 00:00
    next_day = ts.replace(hour=0, minute=0, second=0, microsecond=0)
    from datetime import timedelta

    return next_day + timedelta(days=1)


def funding_slot_key(funding_time: datetime) -> str:
    if funding_time.tzinfo is None:
        funding_time = funding_time.replace(tzinfo=timezone.utc)
    return funding_time.astimezone(timezone.utc).strftime("%Y%m%dT%H")


def should_settle_slot(
    *,
    now: datetime,
    last_settled_key: str | None,
    funding_time: datetime | None = None,
) -> tuple[bool, str]:
    """若已过某一档资金费时间且尚未结算，返回 (True, slot_key)。"""
    ts = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    slot = funding_time or _last_passed_slot(ts)
    key = funding_slot_key(slot)
    if last_settled_key and last_settled_key >= key:
        return False, key
    # 仅在当前时间已过该档后结算
    if ts < slot:
        return False, key
    return True, key


def _last_passed_slot(now: datetime) -> datetime:
    slots = [0, 8, 16]
    for h in reversed(slots):
        candidate = now.replace(hour=h, minute=0, second=0, microsecond=0)
        if candidate <= now:
            return candidate
    from datetime import timedelta

    prev = now.replace(hour=16, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return prev


def parse_premium_index(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": str(data.get("symbol", "")),
        "mark_price": float(data.get("markPrice") or 0),
        "index_price": float(data.get("indexPrice") or 0),
        "last_funding_rate": float(data.get("lastFundingRate") or 0),
        "next_funding_time": int(data.get("nextFundingTime") or 0),
        "time": int(data.get("time") or 0),
    }
