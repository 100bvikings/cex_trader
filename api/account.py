"""模拟盘充值 / 提现 — 不计入交易盈亏。"""

from __future__ import annotations

from typing import Any


def _paper_executor(monitor_ref: Any):
    if monitor_ref is None or not hasattr(monitor_ref, "paper"):
        raise RuntimeError("Monitor not running")
    return monitor_ref.paper


def deposit_cash(db: Any, monitor_ref: Any, *, amount: float) -> dict[str, Any]:
    paper = _paper_executor(monitor_ref)
    with db.session() as conn:
        balance_after = paper.deposit(conn, amount)
    return {
        "ok": True,
        "event": "deposit",
        "amount": round(amount, 2),
        "cash_usdt": round(balance_after, 2),
    }


def withdraw_cash(db: Any, monitor_ref: Any, *, amount: float) -> dict[str, Any]:
    paper = _paper_executor(monitor_ref)
    with db.session() as conn:
        balance_after = paper.withdraw(conn, amount)
    return {
        "ok": True,
        "event": "withdraw",
        "amount": round(amount, 2),
        "cash_usdt": round(balance_after, 2),
    }
