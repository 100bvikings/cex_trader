"""本地模拟盘 — 100,000 USDT 初始资金。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from analysis.db import Database
from core.models import AlertLevel, ScoreBreakdown
from core.pump_detector import passes_tf_buy_confirm
from core.stale_position import (
    load_stale_cleanup_config,
    position_hold_hours,
    select_stale_closures,
)
from trading.buy_guards import passes_buy_guards
from trading.models import TradeRecord, TradeSignal
from trading.fees import buy_fill, realized_pnl, sell_fill
from trading.order_no import make_order_no
from trading.position_slots import load_replace_policy, try_free_slot_for_better_signal

logger = logging.getLogger(__name__)


class PaperTradingExecutor:
    mode = "paper"

    def __init__(
        self,
        config: dict[str, Any],
        db: Database,
        *,
        run_id: str | None = None,
        wallets: Any | None = None,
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
        self.max_open = self._resolve_max_open(paper, self.cfg)
        self.max_per_symbol = self._resolve_max_per_symbol(paper, self.cfg)
        self.buy_triggers = self.cfg.get("buy_triggers", {})
        win_cfg = self.cfg.get("stop_buy_after_win", {})
        self.stop_buy_after_win = bool(win_cfg.get("enabled", False))
        self.win_lock_min_pnl_pct = float(win_cfg.get("min_pnl_pct", 200))
        self.win_lock_scope = win_cfg.get("scope", "session")
        loss_cfg = self.cfg.get("stop_buy_after_loss", {})
        self.stop_buy_after_loss = bool(loss_cfg.get("enabled", False))
        self.loss_cooldown_hours = float(loss_cfg.get("cooldown_hours", 4))
        self.loss_cooldown_min_pnl_pct = float(loss_cfg.get("min_loss_pct", -5))
        self.loss_cooldown_scope = loss_cfg.get("scope", "global")
        self.db = db
        self.run_id = run_id
        self.wallets = wallets
        self._balance = self.initial_balance
        self._positions: dict[int, dict[str, Any]] = {}
        self._buy_locked: set[str] = set()
        self._session_buy_locked = False
        self._buy_cooldown_until: datetime | None = None
        self._symbol_cooldown: dict[str, datetime] = {}
        self._restored = False

    @staticmethod
    def _resolve_max_open(paper: dict[str, Any], trading: dict[str, Any] | None = None, *, fallback: int = 5) -> int:
        """paper 段优先，避免 aggressive_mode 覆盖 trading.max_open_positions 后忽略用户改 paper 段。"""
        trading = trading or {}
        return int(paper.get("max_open_positions", trading.get("max_open_positions", fallback)))

    @staticmethod
    def _resolve_max_per_symbol(
        paper: dict[str, Any], trading: dict[str, Any] | None = None, *, fallback: int = 1
    ) -> int:
        trading = trading or {}
        return int(paper.get("max_position_per_symbol", trading.get("max_position_per_symbol", fallback)))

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
        self.max_open = self._resolve_max_open(paper, self.cfg, fallback=self.max_open)
        self.max_per_symbol = self._resolve_max_per_symbol(paper, self.cfg, fallback=self.max_per_symbol)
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
        self.loss_cooldown_scope = loss_cfg.get("scope", self.loss_cooldown_scope)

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
            if self.wallets is not None:
                self.wallets.restore_from_db(conn)
                self._balance = self.wallets.get("spot")
                if self.db.get_balance_from_snapshots(conn, self.run_id, wallet="spot") is not None:
                    self._restored = True
            else:
                bal = self.db.get_balance_from_snapshots(conn, self.run_id, wallet="spot")
                if bal is not None:
                    self._balance = bal
                    self._restored = True
            rows = self.db.get_open_positions(conn, self.run_id, market="spot")
            for row in rows:
                self._positions[row["id"]] = dict(row)
                self._restored = True

        locks = load_paper_locks(self.db, conn)
        self._session_buy_locked = bool(locks.get("session_locked"))
        self._buy_locked = set(locks.get("symbol_locked", []))
        cd = locks.get("buy_cooldown_until")
        self._buy_cooldown_until = self._parse_iso(cd) if cd else None
        self._symbol_cooldown = {}
        for sym, iso in (locks.get("symbol_cooldowns") or {}).items():
            dt = self._parse_iso(iso)
            if dt is not None:
                self._symbol_cooldown[sym] = dt

    def sync_spot_balance(self, balance: float | None = None) -> None:
        """划转等外部变更后同步现货余额缓存。"""
        if balance is not None:
            self._balance = float(balance)
        elif self.wallets is not None:
            self._balance = self.wallets.get("spot")

    def _apply_spot_delta(
        self,
        conn: Any,
        delta: float,
        *,
        event: str,
        trade_id: int | None = None,
        timestamp: datetime | None = None,
    ) -> float:
        ts = timestamp or datetime.now(timezone.utc)
        if self.wallets is not None:
            bal = self.wallets.apply_delta(
                conn,
                "spot",
                delta,
                event=event,
                trade_id=trade_id,
                timestamp=ts,
            )
            self._balance = bal
            return bal
        self._balance += float(delta)
        if self._balance < -1e-9:
            raise ValueError("insufficient balance")
        self._balance = max(0.0, self._balance)
        self.db.insert_account_snapshot(
            conn,
            timestamp=ts,
            balance_usdt=self._balance,
            event=event,
            trade_id=trade_id,
            run_id=self.run_id,
            delta_usdt=float(delta),
            wallet="spot",
        )
        return self._balance

    def _persist_locks(self, conn: Any) -> None:
        from runtime.state_store import save_paper_locks

        now = datetime.now(timezone.utc)
        symbol_cooldowns = {
            sym: until.isoformat()
            for sym, until in self._symbol_cooldown.items()
            if until > now
        }
        save_paper_locks(
            self.db,
            conn,
            session_locked=self._session_buy_locked,
            symbol_locked=sorted(self._buy_locked),
            buy_cooldown_until=self._cooldown_until_iso(),
            symbol_cooldowns=symbol_cooldowns,
        )

    def init_run(self, conn: Any) -> None:
        if self.wallets is not None:
            fut_cfg = self.cfg.get("futures_paper", {})
            futures_initial = float(fut_cfg.get("initial_balance_usdt", 0.0))
            self.wallets.init_if_needed(
                conn,
                spot_initial=self.initial_balance,
                futures_initial=futures_initial,
            )
            self._balance = self.wallets.get("spot")
            self._restored = True
            # 仅恢复现货持仓与买入锁
            from runtime.state_store import load_paper_locks

            rows = self.db.get_open_positions(conn, self.run_id, market="spot") if self.run_id else []
            for row in rows:
                self._positions[row["id"]] = dict(row)
            locks = load_paper_locks(self.db, conn)
            self._session_buy_locked = bool(locks.get("session_locked"))
            self._buy_locked = set(locks.get("symbol_locked", []))
            cd = locks.get("buy_cooldown_until")
            self._buy_cooldown_until = self._parse_iso(cd) if cd else None
            self._symbol_cooldown = {}
            for sym, iso in (locks.get("symbol_cooldowns") or {}).items():
                dt = self._parse_iso(iso)
                if dt is not None:
                    self._symbol_cooldown[sym] = dt
            return

        self.restore_from_db(conn)
        if not self._restored:
            self.db.insert_account_snapshot(
                conn,
                timestamp=datetime.now(timezone.utc),
                balance_usdt=self._balance,
                event="init",
                run_id=self.run_id,
                wallet="spot",
            )

    def get_balance(self) -> float:
        if self.wallets is not None:
            self._balance = self.wallets.get("spot")
        return self._balance

    def deposit(self, conn: Any, amount: float) -> float:
        amount = float(amount)
        if amount <= 0:
            raise ValueError("amount must be positive")
        return self._apply_spot_delta(conn, amount, event="deposit")

    def withdraw(self, conn: Any, amount: float) -> float:
        amount = float(amount)
        if amount <= 0:
            raise ValueError("amount must be positive")
        if self.get_balance() < amount:
            raise ValueError("insufficient balance")
        return self._apply_spot_delta(conn, -amount, event="withdraw")

    def get_equity(self, mark_price: float | None = None) -> float:
        """余额 + 持仓市值（无市价时用成本价）。"""
        equity = self.get_balance()
        for pos in self.get_open_positions():
            equity += pos["entry_cost_usdt"]
        return equity

    def get_open_positions(self, *, exchange: str | None = None) -> list[dict]:
        opens = [p for p in self._positions.values() if p["status"] == "open"]
        if not exchange or exchange in ("all", ""):
            return opens
        want = exchange.lower()
        return [
            p
            for p in opens
            if str(p.get("exchange") or "binance").lower() == want
        ]

    def _position_size(self, signal: TradeSignal) -> float:
        bal = self.get_balance()
        equity = max(self.get_equity(), bal)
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
        # 热点板块仓位加权（默认 1.0；由评分 details.size_mult 注入）
        try:
            mult = float((signal.score.details or {}).get("size_mult") or 1.0)
        except (TypeError, ValueError):
            mult = 1.0
        if mult > 0 and abs(mult - 1.0) > 1e-9:
            cost *= mult
        return min(cost, bal)

    def is_buy_locked(self, symbol: str) -> bool:
        return self._buy_lock_reason(symbol) is not None

    def _buy_lock_reason(self, symbol: str) -> str | None:
        now = datetime.now(timezone.utc)
        if self.loss_cooldown_scope == "symbol":
            until = self._symbol_cooldown.get(symbol)
            if until is not None:
                if now < until:
                    return f"symbol cooldown until {until.strftime('%H:%M UTC')}"
                del self._symbol_cooldown[symbol]
        elif self._buy_cooldown_until is not None:
            if now < self._buy_cooldown_until:
                return f"global buy cooldown until {self._buy_cooldown_until.strftime('%H:%M UTC')}"
            self._buy_cooldown_until = None
        if not self.stop_buy_after_win:
            return None
        if self._session_buy_locked:
            return "session win-lock active"
        if self.win_lock_scope == "symbol" and symbol in self._buy_locked:
            return f"symbol win-lock ({symbol})"
        return None

    def _is_force_open(self, signal: TradeSignal) -> bool:
        """高优先级强制开仓（如 Upbit 上币）：忽略评分/指标门槛。"""
        force_types = self.buy_triggers.get("force_open_alert_types") or ["UPBIT_LISTING"]
        return signal.alert_type in force_types

    def _buy_skip_reason(
        self, signal: TradeSignal, *, exchange: str = "binance"
    ) -> str | None:
        symbol = signal.symbol
        venue_opens = self.get_open_positions(exchange=exchange)
        if not self.cfg.get("enabled", True):
            return "trading disabled"
        # 强制开仓：跳过等级/类型/评分/动量/1h/追高；仅挡重复持仓与资金不足
        if self._is_force_open(signal):
            sym_open = sum(1 for p in venue_opens if p["symbol"] == symbol)
            if sym_open >= self.max_per_symbol:
                return f"already holding {symbol}"
            open_count = len(venue_opens)
            if open_count >= self.max_open and not self._replace_when_full_enabled():
                return f"max open positions ({open_count}/{self.max_open})"
            cost = self._position_size(signal)
            min_cost = float(self.buy_triggers.get("min_cost_usdt", 5) or 5)
            bal = self.get_balance()
            if bal < max(min_cost, cost * 0.5):
                return f"insufficient balance ({bal:.1f} USDT)"
            return None
        lock_reason = self._buy_lock_reason(symbol)
        if lock_reason:
            return lock_reason
        level = signal.alert_level.value
        if level not in self.buy_triggers.get("alert_levels", ["S", "A"]):
            return f"level {level} not in {self.buy_triggers.get('alert_levels')}"
        allowed = self.buy_triggers.get("alert_types", [])
        if signal.alert_type not in allowed:
            return f"alert_type {signal.alert_type} not allowed"
        if level == "S":
            s_types = self.buy_triggers.get("s_grade_buy_types", ["LISTING_LIVE"])
            if signal.alert_type not in s_types:
                return f"S grade only buys {s_types}"
        min_score = self.buy_triggers.get("min_score")
        if min_score is not None and signal.score.total < float(min_score):
            return f"score {signal.score.total:.1f} < {min_score}"
        metrics = signal.metrics
        if metrics is not None and signal.alert_type != "LISTING_LIVE":
            min_vol = self.buy_triggers.get("min_quote_volume_24h")
            if min_vol is not None and signal.quote_volume_24h is not None:
                if float(signal.quote_volume_24h) < float(min_vol):
                    return (
                        f"low 24h volume ({signal.quote_volume_24h/1e6:.1f}M "
                        f"< {float(min_vol)/1e6:.0f}M)"
                    )
            ok, guard_reason = passes_buy_guards(metrics, signal.score, self.buy_triggers)
            if not ok:
                return guard_reason
            repeat_h = float(self.buy_triggers.get("repeat_alert_hours", 0))
            pullback = float(self.buy_triggers.get("repeat_pullback_4h_pct", 2.0))
            if (
                repeat_h > 0
                and signal.prior_alert_hours_ago is not None
                and signal.prior_alert_hours_ago < repeat_h
                and signal.prior_alert_chg_4h is not None
            ):
                if metrics.change_4h_pct >= float(signal.prior_alert_chg_4h) - pullback:
                    return (
                        f"repeat alert chase (4h {metrics.change_4h_pct:.1f}% "
                        f"vs prior {signal.prior_alert_chg_4h:.1f}%, need -{pullback}% pullback)"
                    )
            if self.buy_triggers.get("require_1h_confirm"):
                # 不设高分豁免：评分 ≥90 的信号恰恰是实盘止损率最高的一组
                if not passes_tf_buy_confirm(metrics, self.buy_triggers, "1h"):
                    return f"no 1h confirm (chg_1h={metrics.change_1h_pct:.1f}%)"
            if self.buy_triggers.get("require_4h_confirm"):
                if not passes_tf_buy_confirm(metrics, self.buy_triggers, "4h"):
                    return f"no 4h confirm (chg_4h={metrics.change_4h_pct:.1f}%)"
        open_count = len(venue_opens)
        # 满仓替换由 on_buy_signal 处理；此处仍拦截以便无替换策略时跳过
        if open_count >= self.max_open and not self._replace_when_full_enabled():
            return f"max open positions ({open_count}/{self.max_open})"
        sym_open = sum(1 for p in venue_opens if p["symbol"] == symbol)
        if sym_open >= self.max_per_symbol:
            return f"already holding {symbol}"
        cost = self._position_size(signal)
        min_cost = self.buy_triggers.get("min_cost_usdt", 100)
        bal = self.get_balance()
        if bal < max(min_cost, cost * 0.5):
            return f"insufficient balance ({bal:.1f} USDT)"
        return None

    def _lock_buys_after_win(self, symbol: str, pnl_pct: float) -> None:
        if not self.stop_buy_after_win or pnl_pct < self.win_lock_min_pnl_pct:
            return
        if self.win_lock_scope == "session":
            self._session_buy_locked = True
        else:
            self._buy_locked.add(symbol)

    def _lock_buys_after_loss(self, symbol: str, signal_time: datetime, pnl_pct: float) -> None:
        if not self.stop_buy_after_loss or pnl_pct > self.loss_cooldown_min_pnl_pct:
            return
        until = signal_time + timedelta(hours=self.loss_cooldown_hours)
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if self.loss_cooldown_scope == "symbol":
            existing = self._symbol_cooldown.get(symbol)
            if existing is None or until > existing:
                self._symbol_cooldown[symbol] = until
        elif self._buy_cooldown_until is None or until > self._buy_cooldown_until:
            self._buy_cooldown_until = until

    def persist_locks(self, conn: Any) -> None:
        self._persist_locks(conn)

    def _can_buy(self, signal: TradeSignal, *, exchange: str = "binance") -> bool:
        return self._buy_skip_reason(signal, exchange=exchange) is None

    def _replace_when_full_enabled(self) -> bool:
        return load_replace_policy({"trading": self.cfg}).enabled

    def _free_spot_slot_if_needed(
        self, signal: TradeSignal, conn: Any, *, exchange: str = "binance"
    ) -> bool:
        """满仓时若新信号更好，平掉盈利最低仓腾出槽位。成功/未满返回 True。"""
        opens = self.get_open_positions(exchange=exchange)
        if len(opens) < self.max_open:
            return True
        policy = load_replace_policy({"trading": self.cfg})
        new_score = float(getattr(signal.score, "total", signal.score) or 0)
        marks = {p["symbol"]: float(signal.price if p["symbol"] == signal.symbol else p["entry_price"]) for p in opens}
        # 用信号价估算同币；其它仓用 entry 会低估浮盈，尽量用 peak 近似
        for p in opens:
            if p["symbol"] != signal.symbol:
                marks[p["symbol"]] = float(p.get("peak_price") or p["entry_price"])
        marks[signal.symbol] = float(signal.price)
        victim = try_free_slot_for_better_signal(
            positions=opens,
            max_open=self.max_open,
            new_score=new_score,
            mark_prices=marks,
            market="spot",
            policy=policy,
            db=self.db,
            conn=conn,
        )
        if not victim:
            logger.info(
                "Skip paper buy %s: max open (%d/%d) and signal not better",
                signal.symbol,
                len(opens),
                self.max_open,
            )
            return False
        closed = self.manual_close(
            conn,
            int(victim["id"]),
            price=float(marks.get(victim["symbol"]) or victim["entry_price"]),
            pct=100.0,
            signal_time=signal.signal_time,
        )
        if not closed:
            logger.info("Skip paper buy %s: failed to close victim %s", signal.symbol, victim.get("symbol"))
            return False
        logger.info(
            "Paper replace closed %s pnl=%+.1f%% for better %s score=%.1f",
            victim.get("symbol"),
            closed.pnl_pct or 0,
            signal.symbol,
            new_score,
        )
        return True

    def on_buy_signal(
        self, signal: TradeSignal, conn: Any, *, exchange: str = "binance"
    ) -> TradeRecord | None:
        venue = (exchange or "binance").lower()
        reason = self._buy_skip_reason(signal, exchange=venue)
        if reason:
            logger.info("Skip paper buy %s: %s", signal.symbol, reason)
            return None
        if not self._free_spot_slot_if_needed(signal, conn, exchange=venue):
            return None

        cost = min(self._position_size(signal), self.get_balance())
        if cost <= 0:
            return None
        price = signal.price
        if price <= 0:
            return None
        quantity, fee_usdt = buy_fill(cost, price, self.fee_rate)
        if quantity <= 0:
            return None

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
                "exchange": venue,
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
            "exchange": venue,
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
                "exchange": venue,
                "run_id": self.run_id,
                "order_no": order_no,
            },
        )
        bal = self._apply_spot_delta(
            conn,
            -cost,
            event="buy",
            trade_id=trade_id,
            timestamp=signal.signal_time,
        )
        return TradeRecord(
            id=trade_id,
            symbol=signal.symbol,
            side="buy",
            price=price,
            quantity=quantity,
            cost_usdt=cost,
            balance_after=bal,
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

        pos["status"] = "closed"
        self.db.close_position(conn, position_id, signal.signal_time)
        self._lock_buys_after_win(pos["symbol"], pnl_pct)
        self._lock_buys_after_loss(pos["symbol"], signal.signal_time, pnl_pct)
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
                "exchange": str(pos.get("exchange") or "binance").lower(),
            },
        )
        bal = self._apply_spot_delta(
            conn,
            net_proceeds,
            event="sell",
            trade_id=trade_id,
            timestamp=signal.signal_time,
        )
        return TradeRecord(
            id=trade_id,
            symbol=signal.symbol,
            side="sell",
            price=price,
            quantity=quantity,
            cost_usdt=net_proceeds,
            balance_after=bal,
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
        if str(row["market"] or "spot") != "spot":
            return None
        pos = dict(row)
        self._positions[position_id] = pos
        return pos

    def run_stale_cleanup(
        self,
        conn: Any,
        now: datetime,
        rest: Any,
        root_config: dict[str, Any],
    ) -> list[TradeRecord]:
        """北京时间凌晨清理低效持仓，释放槽位。"""
        cfg = load_stale_cleanup_config(root_config)
        if not cfg.enabled:
            return []
        positions = self.get_open_positions()
        if len(positions) < cfg.trigger_min_open:
            return []

        items: list[tuple[dict[str, Any], float, float, float]] = []
        for pos in positions:
            symbol = pos["symbol"]
            try:
                price = rest.get_spot_price(symbol)
                if price <= 0:
                    continue
                raw = rest.get_klines(symbol, "5m", market="spot", limit=72)
                from core.models import Candle, Market
                from core.pump_detector import compute_pump_metrics

                candles = [Candle.from_kline(k) for k in raw]
                metrics = compute_pump_metrics(
                    candles, Market.SPOT, root_config.get("pump", {}), 5
                )
                change_4h = float(metrics.change_4h_pct) if metrics else 0.0
            except Exception as exc:
                logger.warning("Stale cleanup metrics %s failed: %s", symbol, exc)
                continue
            entry = float(pos["entry_price"])
            pnl_pct = (price / entry - 1) * 100
            hold_h = position_hold_hours(pos.get("entry_time"), now)
            items.append((pos, pnl_pct, hold_h, change_4h))

        to_close = select_stale_closures(items, cfg)
        if not to_close:
            return []

        records: list[TradeRecord] = []
        for pos, reason in to_close:
            try:
                price = rest.get_spot_price(pos["symbol"])
            except Exception:
                continue
            if price <= 0:
                continue
            ts = TradeSignal(
                symbol=pos["symbol"],
                market="spot",
                side="sell",
                price=price,
                alert_type="STALE_CLEANUP",
                alert_level=AlertLevel.A,
                score=ScoreBreakdown(),
                signal_time=now,
                reason=reason,
            )
            rec = self.on_sell_signal(ts, int(pos["id"]), conn)
            if rec:
                records.append(rec)
                logger.info(
                    "Stale cleanup SELL %s @ %s pnl=%+.1f%% (%s)",
                    pos["symbol"],
                    price,
                    rec.pnl_pct or 0,
                    reason,
                )
        return records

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
        self._lock_buys_after_loss(pos["symbol"], now, pnl_pct)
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
                "exchange": str(pos.get("exchange") or "binance").lower(),
            },
        )
        bal = self._apply_spot_delta(
            conn,
            net_proceeds,
            event="sell",
            trade_id=trade_id,
            timestamp=now,
        )
        return TradeRecord(
            id=trade_id,
            symbol=pos["symbol"],
            side="sell",
            price=price,
            quantity=sell_qty,
            cost_usdt=net_proceeds,
            balance_after=bal,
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
