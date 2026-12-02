"""现货 / USDT-M 合约双钱包（隔离余额 + 划转）。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

Wallet = Literal["spot", "usdt_m"]
VALID_WALLETS: tuple[Wallet, ...] = ("spot", "usdt_m")


def ensure_wallet(wallet: str) -> Wallet:
    w = str(wallet).strip().lower()
    if w not in VALID_WALLETS:
        raise ValueError(f"wallet must be one of {VALID_WALLETS}")
    return w  # type: ignore[return-value]


class DualWalletLedger:
    """内存余额 + account_snapshots(wallet) 持久化。"""

    def __init__(
        self,
        db: Any,
        *,
        run_id: str = "live",
        spot_initial: float = 0.0,
        futures_initial: float = 0.0,
    ) -> None:
        self.db = db
        self.run_id = run_id
        self._balances: dict[Wallet, float] = {
            "spot": float(spot_initial),
            "usdt_m": float(futures_initial),
        }
        self._restored = False

    def get(self, wallet: Wallet | str) -> float:
        return float(self._balances[ensure_wallet(wallet)])

    def snapshot(self) -> dict[str, float]:
        return {
            "spot": round(self._balances["spot"], 8),
            "usdt_m": round(self._balances["usdt_m"], 8),
        }

    def restore_from_db(self, conn: Any) -> None:
        for wallet in VALID_WALLETS:
            bal = self.db.get_balance_from_snapshots(conn, self.run_id, wallet=wallet)
            if bal is not None:
                self._balances[wallet] = float(bal)
                self._restored = True

    def init_if_needed(
        self,
        conn: Any,
        *,
        spot_initial: float,
        futures_initial: float = 0.0,
    ) -> None:
        self.restore_from_db(conn)
        now = datetime.now(timezone.utc)
        if self.db.get_balance_from_snapshots(conn, self.run_id, wallet="spot") is None:
            self._balances["spot"] = float(spot_initial)
            self.db.insert_account_snapshot(
                conn,
                timestamp=now,
                balance_usdt=self._balances["spot"],
                event="init",
                run_id=self.run_id,
                wallet="spot",
                exchange="binance",
            )
            self._restored = True
        if self.db.get_balance_from_snapshots(conn, self.run_id, wallet="usdt_m") is None:
            self._balances["usdt_m"] = float(futures_initial)
            self.db.insert_account_snapshot(
                conn,
                timestamp=now,
                balance_usdt=self._balances["usdt_m"],
                event="init",
                run_id=self.run_id,
                wallet="usdt_m",
                exchange="binance",
            )
            self._restored = True

    def apply_delta(
        self,
        conn: Any,
        wallet: Wallet | str,
        delta: float,
        *,
        event: str,
        trade_id: int | None = None,
        timestamp: datetime | None = None,
    ) -> float:
        w = ensure_wallet(wallet)
        new_bal = self._balances[w] + float(delta)
        if new_bal < -1e-9:
            raise ValueError(f"insufficient {w} balance")
        self._balances[w] = max(0.0, new_bal)
        ts = timestamp or datetime.now(timezone.utc)
        self.db.insert_account_snapshot(
            conn,
            timestamp=ts,
            balance_usdt=self._balances[w],
            event=event,
            trade_id=trade_id,
            run_id=self.run_id,
            delta_usdt=float(delta),
            wallet=w,
            exchange="binance",
        )
        return self._balances[w]

    def transfer(
        self,
        conn: Any,
        *,
        from_wallet: Wallet | str,
        to_wallet: Wallet | str,
        amount: float,
        timestamp: datetime | None = None,
    ) -> dict[str, Any]:
        src = ensure_wallet(from_wallet)
        dst = ensure_wallet(to_wallet)
        amt = float(amount)
        if src == dst:
            raise ValueError("from_wallet and to_wallet must differ")
        if amt <= 0:
            raise ValueError("amount must be positive")
        if self._balances[src] < amt:
            raise ValueError(f"insufficient {src} balance")

        ts = timestamp or datetime.now(timezone.utc)
        transfer_id = self.db.insert_transfer(
            conn,
            {
                "from_wallet": src,
                "to_wallet": dst,
                "amount_usdt": amt,
                "timestamp": ts.isoformat(),
                "run_id": self.run_id,
                "exchange": "binance",
            },
        )
        self.apply_delta(conn, src, -amt, event="transfer_out", timestamp=ts)
        self.apply_delta(conn, dst, amt, event="transfer_in", timestamp=ts)
        return {
            "ok": True,
            "transfer_id": transfer_id,
            "from_wallet": src,
            "to_wallet": dst,
            "amount": round(amt, 8),
            "balances": self.snapshot(),
        }
