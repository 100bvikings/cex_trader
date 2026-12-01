"""模拟盘充值 / 提现 / 钱包划转 — 充提不计入交易盈亏。"""

from __future__ import annotations

from typing import Any

from trading.mode_util import is_binance_demo, trading_mode


def _paper_executor(monitor_ref: Any):
    if monitor_ref is None or not hasattr(monitor_ref, "paper"):
        raise RuntimeError("Monitor not running")
    return monitor_ref.paper


def _wallets(monitor_ref: Any):
    if monitor_ref is None or not hasattr(monitor_ref, "wallets"):
        raise RuntimeError("Monitor not running")
    wallets = monitor_ref.wallets
    if wallets is None:
        raise RuntimeError("Wallets not available")
    return wallets


def _reject_local_cash_ops(monitor_ref: Any) -> None:
    cfg = getattr(monitor_ref, "config", None) or {}
    if is_binance_demo(cfg) or trading_mode(cfg) == "live":
        raise ValueError(
            "当前为币安模拟盘/实盘模式：余额与手续费以交易所为准，"
            "请在 demo.binance.com 充值/划转，本地不支持充提"
        )


def deposit_cash(db: Any, monitor_ref: Any, *, amount: float) -> dict[str, Any]:
    _reject_local_cash_ops(monitor_ref)
    paper = _paper_executor(monitor_ref)
    with db.session() as conn:
        balance_after = paper.deposit(conn, amount)
    return {
        "ok": True,
        "event": "deposit",
        "amount": round(amount, 2),
        "cash_usdt": round(balance_after, 2),
        "wallets": _wallet_payload(monitor_ref, balance_after),
    }


def withdraw_cash(db: Any, monitor_ref: Any, *, amount: float) -> dict[str, Any]:
    _reject_local_cash_ops(monitor_ref)
    paper = _paper_executor(monitor_ref)
    with db.session() as conn:
        balance_after = paper.withdraw(conn, amount)
    return {
        "ok": True,
        "event": "withdraw",
        "amount": round(amount, 2),
        "cash_usdt": round(balance_after, 2),
        "wallets": _wallet_payload(monitor_ref, balance_after),
    }


def transfer_wallets(
    db: Any,
    monitor_ref: Any,
    *,
    from_wallet: str,
    to_wallet: str,
    amount: float,
) -> dict[str, Any]:
    _reject_local_cash_ops(monitor_ref)
    wallets = _wallets(monitor_ref)
    with db.session() as conn:
        result = wallets.transfer(
            conn,
            from_wallet=from_wallet,
            to_wallet=to_wallet,
            amount=amount,
        )
    paper = getattr(monitor_ref, "paper", None)
    if paper is not None and hasattr(paper, "sync_spot_balance"):
        paper.sync_spot_balance(wallets.get("spot"))
    return result


def list_wallets(monitor_ref: Any, config: dict[str, Any] | None = None) -> dict[str, Any]:
    if monitor_ref is not None and hasattr(monitor_ref, "exchange_wallets"):
        snap = monitor_ref.exchange_wallets()
        return {"ok": True, "wallets": snap, "cash_usdt": snap.get("spot", 0.0)}
    cfg = config or getattr(monitor_ref, "config", None) or {}
    if is_binance_demo(cfg) or trading_mode(cfg) == "live":
        from trading.exchange_balances import fetch_exchange_wallets

        snap = fetch_exchange_wallets(cfg)
        if snap:
            return {"ok": True, "wallets": snap, "cash_usdt": snap.get("spot", 0.0)}
    wallets = _wallets(monitor_ref)
    snap = wallets.snapshot()
    return {"ok": True, "wallets": snap, "cash_usdt": snap["spot"]}


def _wallet_payload(monitor_ref: Any, spot_fallback: float) -> dict[str, float]:
    if monitor_ref is not None and hasattr(monitor_ref, "exchange_wallets"):
        return monitor_ref.exchange_wallets()
    wallets = getattr(monitor_ref, "wallets", None)
    if wallets is not None:
        return wallets.snapshot()
    return {"spot": round(spot_fallback, 2), "usdt_m": 0.0}
