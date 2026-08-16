"""本地模拟盘 — 100,000 USDT 初始资金。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from analysis.db import Database
from core.models import AlertLevel
from trading.models import TradeRecord, TradeSignal
from trading.fees import buy_fill, realized_pnl, sell_fill
from trading.order_no import make_order_no


class PaperTradingExecutor:
    mode = "paper"

    def __init__(
        self,
        config: dict[str, Any],
        db: Database,
        *,
        run_id: str | None = None,
    ) -> None:
        self.cfg = config.get("trading", {})
        self.aggressive = config.get("aggressive_mode", {}).get("enabled", False)
        paper = self.cfg.get("paper", {})
        self.initial_balance = float(paper.get("initial_balance_usdt", 100000))
        self.fee_rate = float(paper.get("fee_rate", 0.001))
        self.fixed_usdt = float(paper.get("fixed_usdt", 500))
        self.position_size_mode = paper.get("position_size_mode", "fixed_usdt")
        self.fixed_pct = float(paper.get("fixed_pct", 0.05))
        self.position_by_level = self.cfg.get("position_by_level", {})
        self.max_position_pct_equity = float(self.cfg.get("max_position_pct_equity", 1.0))
        self.max_open = int(self.cfg.get("max_open_positions", paper.get("max_open_positions", 10)))
        self.max_per_symbol = int(self.cfg.get("max_position_per_symbol", paper.get("max_position_per_symbol", 1)))
        self.buy_triggers = self.cfg.get("buy_triggers", {})
        win_cfg = self.cfg.get("stop_buy_after_win", {})
        self.stop_buy_after_win = bool(win_cfg.get("enabled", False))
        self.win_lock_min_pnl_pct = float(win_cfg.get("min_pnl_pct", 200))
        self.win_lock_scope = win_cfg.get("scope", "session")
        loss_cfg = self.cfg.get("stop_buy_after_loss", {})
        self.stop_buy_after_loss = bool(loss_cfg.get("enabled", False))
        self.loss_cooldown_hours = float(loss_cfg.get("cooldown_hours", 4))
        self.loss_cooldown_min_pnl_pct = float(loss_cfg.get("min_loss_pct", -5))
        self.db = db
        self.run_id = run_id
        self._balance = self.initial_balance
        self._positions: dict[int, dict[str, Any]] = {}
        self._buy_locked: set[str] = set()
        self._session_buy_locked = False
        self._buy_cooldown_until: datetime | None = None
        self._restored = False

    def reload_config(self, config: dict[str, Any]) -> None:
        """热加载交易参数（不重置余额与持仓）。"""
        self.cfg = config.get("trading", {})
        self.aggressive = config.get("aggressive_mode", {}).get("enabled", False)
        paper = self.cfg.get("paper", {})
        self.initial_balance = float(paper.get("initial_balance_usdt", self.initial_balance))
        self.fee_rate = float(paper.get("fee_rate", self.fee_rate))
        self.fixed_usdt = float(paper.get("fixed_usdt", self.fixed_usdt))
        self.position_size_mode = paper.get("position_size_mode", self.position_size_mode)
        self.fixed_pct = float(paper.get("fixed_pct", self.fixed_pct))
        self.position_by_level = self.cfg.get("position_by_level", self.position_by_level)
        self.max_position_pct_equity = float(
            self.cfg.get("max_position_pct_equity", self.max_position_pct_equity)
        )
        self.max_open = int(self.cfg.get("max_open_positions", paper.get("max_open_positions", self.max_open)))
        self.max_per_symbol = int(
            self.cfg.get("max_position_per_symbol", paper.get("max_position_per_symbol", self.max_per_symbol))
        )
        self.buy_triggers = self.cfg.get("buy_triggers", self.buy_triggers)
        win_cfg = self.cfg.get("stop_buy_after_win", {})
        self.stop_buy_after_win = bool(win_cfg.get("enabled", self.stop_buy_after_win))
        self.win_lock_min_pnl_pct = float(win_cfg.get("min_pnl_pct", self.win_lock_min_pnl_pct))
        self.win_lock_scope = win_cfg.get("scope", self.win_lock_scope)
        loss_cfg = self.cfg.get("stop_buy_after_loss", {})
        self.stop_buy_after_loss = bool(loss_cfg.get("enabled", self.stop_buy_after_loss))
        self.loss_cooldown_hours = float(loss_cfg.get("cooldown_hours", self.loss_cooldown_hours))
        self.loss_cooldown_min_pnl_pct = float(
            loss_cfg.get("min_loss_pct", self.loss_cooldown_min_pnl_pct)
        )

    def _parse_iso(self, iso: str) -> datetime | None:
        try:
            dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt
        except (ValueError, TypeError):
            return None

    def _cooldown_until_iso(self) -> str | None:
        if self._buy_cooldown_until is None:
            return None
        return self._buy_cooldown_until.isoformat()

    def restore_from_db(self, conn: Any) -> None:
        """从 SQLite 恢复余额、持仓、买入锁（服务重启不丢状态）。"""
        from runtime.state_store import load_paper_locks

        if self.run_id:
            bal = self.db.get_balance_from_snapshots(conn, self.run_id)
            if bal is not None:
                self._balance = bal
                self._restored = True
            rows = self.db.get_open_positions(conn, self.run_id)
            for row in rows:
                self._positions[row["id"]] = dict(row)
                self._restored = True

        locks = load_paper_locks(self.db, conn)
        self._session_buy_locked = bool(locks.get("session_locked"))
        self._buy_locked = set(locks.get("symbol_locked", []))
        cd = locks.get("buy_cooldown_until")
        self._buy_cooldown_until = self._parse_iso(cd) if cd else None

    def _persist_locks(self, conn: Any) -> None:
        from runtime.state_store import save_paper_locks

        save_paper_locks(
            self.db,
            conn,
            session_locked=self._session_buy_locked,
            symbol_locked=sorted(self._buy_locked),
            buy_cooldown_until=self._cooldown_until_iso(),
        )

    def init_run(self, conn: Any) -> None:
        from datetime import datetime, timezone

        self.restore_from_db(conn)
        if not self._restored:
            self.db.insert_account_snapshot(
                conn,
                timestamp=datetime.now(timezone.utc),
                balance_usdt=self._balance,
                event="init",
                run_id=self.run_id,
            )

    def get_balance(self) -> float:
        return self._balance

    def deposit(self, conn: Any, amount: float) -> float:
        amount = float(amount)
        if amount <= 0:
            raise ValueError("amount must be positive")
        self._balance += amount
        now = datetime.now(timezone.utc)
        self.db.insert_account_snapshot(
            conn,
            timestamp=now,
            balance_usdt=self._balance,
            event="deposit",
            run_id=self.run_id,
            delta_usdt=amount,
        )
        return self._balance

    def withdraw(self, conn: Any, amount: float) -> float:
        amount = float(amount)
        if amount <= 0:
            raise ValueError("amount must be positive")
        if self._balance < amount:
            raise ValueError("insufficient balance")
        self._balance -= amount
        now = datetime.now(timezone.utc)
        self.db.insert_account_snapshot(
            conn,
            timestamp=now,
            balance_usdt=self._balance,
            event="withdraw",
            run_id=self.run_id,
            delta_usdt=-amount,
        )
        return self._balance

    def get_equity(self, mark_price: float | None = None) -> float:
        """余额 + 持仓市值（无市价时用成本价）。"""
        equity = self._balance
        for pos in self.get_open_positions():
            equity += pos["entry_cost_usdt"]
        return equity

    def get_open_positions(self) -> list[dict]:
        return [p for p in self._positions.values() if p["status"] == "open"]

    def _position_size(self, signal: TradeSignal) -> float:
        equity = max(self.get_equity(), self._balance)
        level = signal.alert_level.value
        if self.position_by_level:
            pct = float(self.position_by_level.get(level, self.position_by_level.get("A", 0.1)))
            cost = equity * pct
        elif self.position_size_mode == "fixed_pct":
            cost = equity * self.fixed_pct
        else:
            cost = self.fixed_usdt
        if self.max_position_pct_equity < 1.0:
            cost = min(cost, equity * self.max_position_pct_equity)
        return min(cost, self._balance)

    def is_buy_locked(self, symbol: str) -> bool:
        if self._buy_cooldown_until is not None:
            now = datetime.now(timezone.utc)
            if now < self._buy_cooldown_until:
                return True
            self._buy_cooldown_until = None
        if not self.stop_buy_after_win:
            return False
        if self._session_buy_locked:
            return True
        if self.win_lock_scope == "symbol" and symbol in self._buy_locked:
            return True
        return False

    def _lock_buys_after_win(self, symbol: str, pnl_pct: float) -> None:
        if not self.stop_buy_after_win or pnl_pct < self.win_lock_min_pnl_pct:
            return
        if self.win_lock_scope == "session":
            self._session_buy_locked = True
        else:
            self._buy_locked.add(symbol)

    def _lock_buys_after_loss(self, signal_time: datetime, pnl_pct: float) -> None:
        if not self.stop_buy_after_loss or pnl_pct > self.loss_cooldown_min_pnl_pct:
            return
        until = signal_time + timedelta(hours=self.loss_cooldown_hours)
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if self._buy_cooldown_until is None or until > self._buy_cooldown_until:
            self._buy_cooldown_until = until

    def persist_locks(self, conn: Any) -> None:
        self._persist_locks(conn)

    def _can_buy(self, signal: TradeSignal) -> bool:
        if not self.cfg.get("enabled", True):
            return False
        if self.is_buy_locked(signal.symbol):
            return False
        level = signal.alert_level.value
        if level not in self.buy_triggers.get("alert_levels", ["S", "A"]):
            return False
        allowed = self.buy_triggers.get("alert_types", [])
        if signal.alert_type not in allowed:
            return False
        if level == "S":
            s_types = self.buy_triggers.get("s_grade_buy_types", ["LISTING_LIVE"])
            if signal.alert_type not in s_types:
                return False
        open_count = len(self.get_open_positions())
        if open_count >= self.max_open:
            return False
        sym_open = sum(1 for p in self.get_open_positions() if p["symbol"] == signal.symbol)
        if sym_open >= self.max_per_symbol:
            return False
        cost = self._position_size(signal)
        min_cost = self.buy_triggers.get("min_cost_usdt", 100)
        if self._balance < max(min_cost, cost * 0.5):
            return False
        return True

    def on_buy_signal(self, signal: TradeSignal, conn: Any) -> TradeRecord | None:
        if not self._can_buy(signal):
            return None

        cost = min(self._position_size(signal), self._balance)
        if cost <= 0:
            return None
        price = signal.price
        if price <= 0:
            return None
        quantity, fee_usdt = buy_fill(cost, price, self.fee_rate)
        if quantity <= 0:
            return None
        self._balance -= cost

        pos_id = self.db.insert_position(
            conn,
            {
                "symbol": signal.symbol,
                "market": "spot",
                "entry_price": price,
                "entry_cost_usdt": cost,
                "quantity": quantity,
                "peak_price": price,
                "entry_time": signal.signal_time.isoformat(),
                "run_id": self.run_id,
            },
        )
        self._positions[pos_id] = {
            "id": pos_id,
            "symbol": signal.symbol,
            "entry_price": price,
            "entry_cost_usdt": cost,
            "quantity": quantity,
            "peak_price": price,
            "entry_time": signal.signal_time.isoformat(),
            "status": "open",
        }

        order_no = make_order_no("buy", signal.symbol, signal.signal_time)

        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": "paper",
                "symbol": signal.symbol,
                "market": "spot",
                "side": "buy",
                "price": price,
                "quantity": quantity,
                "cost_usdt": cost,
                "fee_usdt": fee_usdt,
                "alert_type": signal.alert_type,
                "alert_level": signal.alert_level.value,
                "score": signal.score.total,
                "score_breakdown": signal.score.to_dict(),
                "signal_time": signal.signal_time.isoformat(),
                "position_id": pos_id,
                "run_id": self.run_id,
                "order_no": order_no,
            },
        )
        self.db.insert_account_snapshot(
            conn,
            timestamp=signal.signal_time,
            balance_usdt=self._balance,
            event="buy",
            trade_id=trade_id,
            run_id=self.run_id,
        )
        return TradeRecord(
            id=trade_id,
            symbol=signal.symbol,
            side="buy",
            price=price,
            quantity=quantity,
            cost_usdt=cost,
            balance_after=self._balance,
            position_id=pos_id,
            order_no=order_no,
            fee_usdt=fee_usdt,
        )

    def on_sell_signal(self, signal: TradeSignal, position_id: int, conn: Any) -> TradeRecord | None:
        pos = self._positions.get(position_id)
        if not pos or pos["status"] != "open":
            return None

        price = signal.price
        quantity = pos["quantity"]
        _, net_proceeds, fee_usdt = sell_fill(quantity, price, self.fee_rate)
        entry_cost = pos["entry_cost_usdt"]
        pnl_usdt, pnl_pct = realized_pnl(entry_cost, net_proceeds)

        self._balance += net_proceeds
        pos["status"] = "closed"
        self.db.close_position(conn, position_id, signal.signal_time)
        self._lock_buys_after_win(pos["symbol"], pnl_pct)
        self._lock_buys_after_loss(signal.signal_time, pnl_pct)
        self.persist_locks(conn)

        order_no = make_order_no("sell", signal.symbol, signal.signal_time)

        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": "paper",
                "symbol": signal.symbol,
                "market": "spot",
                "side": "sell",
                "price": price,
                "quantity": quantity,
                "cost_usdt": net_proceeds,
                "fee_usdt": fee_usdt,
                "alert_type": signal.alert_type,
                "alert_level": signal.alert_level.value,
                "score": signal.score.total,
                "score_breakdown": signal.score.to_dict(),
                "signal_time": signal.signal_time.isoformat(),
                "position_id": position_id,
                "pnl_usdt": pnl_usdt,
                "pnl_pct": pnl_pct,
                "run_id": self.run_id,
                "order_no": order_no,
            },
        )
        self.db.insert_account_snapshot(
            conn,
            timestamp=signal.signal_time,
            balance_usdt=self._balance,
            event="sell",
            trade_id=trade_id,
            run_id=self.run_id,
        )
        return TradeRecord(
            id=trade_id,
            symbol=signal.symbol,
            side="sell",
            price=price,
            quantity=quantity,
            cost_usdt=net_proceeds,
            balance_after=self._balance,
            position_id=position_id,
            pnl_usdt=pnl_usdt,
            pnl_pct=pnl_pct,
            order_no=order_no,
            fee_usdt=fee_usdt,
        )

    def _resolve_open_position(self, conn: Any, position_id: int) -> dict[str, Any] | None:
        pos = self._positions.get(position_id)
        if pos and pos.get("status") == "open":
            return pos
        row = self.db.get_position_by_id(conn, position_id)
        if not row or row["status"] != "open":
            return None
        pos = dict(row)
        self._positions[position_id] = pos
        return pos

    def manual_close(
        self,
        conn: Any,
        position_id: int,
        *,
        price: float,
        pct: float = 100.0,
        signal_time: datetime | None = None,
    ) -> TradeRecord | None:
        """手动平仓 — 支持部分卖出（pct 1–100）。"""
        from core.models import AlertLevel, ScoreBreakdown

        pos = self._resolve_open_position(conn, position_id)
        if not pos or price <= 0:
            return None

        pct_clamped = max(1.0, min(100.0, float(pct)))
        sell_ratio = pct_clamped / 100.0
        total_qty = float(pos["quantity"])
        total_cost = float(pos["entry_cost_usdt"])
        sell_qty = total_qty * sell_ratio
        sell_cost = total_cost * sell_ratio
        if sell_qty <= 0 or sell_cost <= 0:
            return None

        now = signal_time or datetime.now(timezone.utc)
        _, net_proceeds, fee_usdt = sell_fill(sell_qty, price, self.fee_rate)
        pnl_usdt, pnl_pct = realized_pnl(sell_cost, net_proceeds)

        self._balance += net_proceeds
        full_close = pct_clamped >= 99.99 or sell_ratio >= 0.9999

        if full_close:
            pos["status"] = "closed"
            self.db.close_position(conn, position_id, now)
        else:
            pos["quantity"] = total_qty - sell_qty
            pos["entry_cost_usdt"] = total_cost - sell_cost
            self.db.update_position_size(
                conn,
                position_id,
                quantity=pos["quantity"],
                entry_cost_usdt=pos["entry_cost_usdt"],
            )

        self._lock_buys_after_win(pos["symbol"], pnl_pct)
        self._lock_buys_after_loss(now, pnl_pct)
        self.persist_locks(conn)

        ts = TradeSignal(
            symbol=pos["symbol"],
            market="spot",
            side="sell",
            price=price,
            alert_type="MANUAL_CLOSE",
            alert_level=AlertLevel.A,
            score=ScoreBreakdown(),
            signal_time=now,
            reason=f"manual close {pct_clamped:.0f}%",
        )
        order_no = make_order_no("sell", pos["symbol"], now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": "paper",
                "symbol": pos["symbol"],
                "market": "spot",
                "side": "sell",
                "price": price,
                "quantity": sell_qty,
                "cost_usdt": net_proceeds,
                "fee_usdt": fee_usdt,
                "alert_type": ts.alert_type,
                "alert_level": ts.alert_level.value,
                "score": 0.0,
                "score_breakdown": {"manual": True, "close_pct": pct_clamped},
                "signal_time": now.isoformat(),
                "position_id": position_id,
                "pnl_usdt": pnl_usdt,
                "pnl_pct": pnl_pct,
                "run_id": self.run_id,
                "order_no": order_no,
            },
        )
        self.db.insert_account_snapshot(
            conn,
            timestamp=now,
            balance_usdt=self._balance,
            event="sell",
            trade_id=trade_id,
            run_id=self.run_id,
        )
        return TradeRecord(
            id=trade_id,
            symbol=pos["symbol"],
            side="sell",
            price=price,
            quantity=sell_qty,
            cost_usdt=net_proceeds,
            balance_after=self._balance,
            position_id=position_id,
            pnl_usdt=pnl_usdt,
            pnl_pct=pnl_pct,
            order_no=order_no,
            fee_usdt=fee_usdt,
        )

    def manual_close_all(
        self,
        conn: Any,
        prices: dict[str, float],
        *,
        signal_time: datetime | None = None,
    ) -> list[TradeRecord]:
        records: list[TradeRecord] = []
        for pos in list(self.get_open_positions()):
            price = prices.get(pos["symbol"])
            if not price or price <= 0:
                continue
            rec = self.manual_close(conn, int(pos["id"]), price=price, pct=100.0, signal_time=signal_time)
            if rec:
                records.append(rec)
        return records

    def close_all_at_price(self, symbol: str, price: float, signal_time: Any, conn: Any, alert_type: str = "BACKTEST_END") -> list[TradeRecord]:
        records = []
        for pos in list(self.get_open_positions()):
            if pos["symbol"] != symbol:
                continue
            from core.models import AlertLevel, ScoreBreakdown

            ts = TradeSignal(
                symbol=symbol,
                market="spot",
                side="sell",
                price=price,
                alert_type=alert_type,
                alert_level=AlertLevel.A,
                score=ScoreBreakdown(),
                signal_time=signal_time,
            )
            rec = self.on_sell_signal(ts, pos["id"], conn)
            if rec:
                records.append(rec)
        return records

    def update_peak(self, position_id: int, price: float, conn: Any | None = None) -> None:
        pos = self._positions.get(position_id)
        if pos and pos["status"] == "open":
            pos["peak_price"] = max(pos["peak_price"], price)
            if conn is not None:
                self.db.update_position_peak(conn, position_id, pos["peak_price"])
