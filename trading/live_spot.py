"""币安现货执行（默认对接 Demo Trading；手续费以交易所成交回报为准）。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from analysis.db import Database
from core.stale_position import (
    load_stale_cleanup_config,
    position_hold_hours,
    select_stale_closures,
)
from trading.binance_signed import (
    BinanceSignedClient,
    demo_spot_base_url,
    resolve_demo_credentials,
)
from trading.exchange_fees import parse_spot_order_fills
from trading.models import TradeRecord, TradeSignal
from trading.mode_util import is_binance_demo, trading_mode
from trading.order_no import make_order_no
from trading.paper import PaperTradingExecutor
from trading.position_slots import load_replace_policy, try_free_slot_for_better_signal

logger = logging.getLogger(__name__)


class LiveSpotExecutor:
    """现货市价买卖；余额/持仓以交易所为准，本地 DB 只镜像成交。

    买入门槛/风控复用 PaperTradingExecutor 的策略过滤器。
    """

    mode = "binance_demo"
    market = "spot"

    def __init__(
        self,
        config: dict[str, Any],
        db: Database,
        *,
        run_id: str = "live",
        wallets: Any | None = None,
    ) -> None:
        self.db = db
        self.run_id = run_id
        self.wallets = wallets
        self._positions: dict[int, dict[str, Any]] = {}
        self._client: BinanceSignedClient | None = None
        # 仅用于 buy_triggers / win-lock / stale 选择；不下本地单
        self._strategy = PaperTradingExecutor(config, db, run_id=run_id, wallets=None)
        self.reload_config(config)

    def reload_config(self, config: dict[str, Any]) -> None:
        self.config = config
        self._strategy.reload_config(config)
        trading = config.get("trading", {})
        live = trading.get("live", {})
        mode = trading_mode(config)
        paper = trading.get("paper", {})
        self.fixed_usdt = float(paper.get("fixed_usdt", 500))
        self.max_open = int(paper.get("max_open_positions", trading.get("max_open_positions", 5)))
        self.max_per_symbol = int(
            paper.get("max_position_per_symbol", trading.get("max_position_per_symbol", 1))
        )
        self._replace_policy = load_replace_policy(config)

        if mode == "binance_demo":
            self.enabled = bool(trading.get("enabled", True)) and bool(
                live.get("spot_enabled", False)
            )
        elif mode == "live":
            self.enabled = bool(live.get("enabled")) and bool(live.get("spot_enabled"))
        else:
            self.enabled = False

        import os

        if mode == "live":
            key = os.environ.get("BINANCE_API_KEY", "").strip()
            secret = os.environ.get("BINANCE_API_SECRET", "").strip()
            base = str(config.get("binance", {}).get("spot_base_url") or "https://api.binance.com")
        else:
            key, secret = resolve_demo_credentials()
            base = demo_spot_base_url()

        if base.rstrip("/").endswith("/api"):
            base = base.rstrip("/")[: -len("/api")]
        delay = float(config.get("binance", {}).get("request_delay", 0.05))
        if self._client:
            self._client.close()
        self._client = BinanceSignedClient(
            api_key=key,
            api_secret=secret,
            base_url=base.rstrip("/"),
            request_delay=delay,
        )
        self.mode = "binance_demo" if is_binance_demo(config) else "live"

    @property
    def client(self) -> BinanceSignedClient:
        assert self._client is not None
        return self._client

    def restore_from_db(self, conn: Any) -> None:
        rows = self.db.get_open_positions(conn, self.run_id, market="spot")
        self._positions = {int(r["id"]): dict(r) for r in rows}
        self._strategy._positions = dict(self._positions)

    def init_run(self, conn: Any) -> None:
        self.restore_from_db(conn)
        # 策略锁状态仍可从 DB 恢复
        from runtime.state_store import load_paper_locks

        locks = load_paper_locks(self.db, conn)
        self._strategy._session_buy_locked = bool(locks.get("session_locked"))
        self._strategy._buy_locked = set(locks.get("symbol_locked", []))
        cd = locks.get("buy_cooldown_until")
        self._strategy._buy_cooldown_until = self._strategy._parse_iso(cd) if cd else None
        self._strategy._symbol_cooldown = {}
        for sym, iso in (locks.get("symbol_cooldowns") or {}).items():
            dt = self._strategy._parse_iso(iso)
            if dt is not None:
                self._strategy._symbol_cooldown[sym] = dt

    def get_open_positions(self) -> list[dict[str, Any]]:
        return [p for p in self._positions.values() if p.get("status") == "open"]

    def get_balance(self) -> float:
        try:
            data = self.client.request("GET", "/api/v3/account", signed=True)
            for bal in data.get("balances", []):
                if bal.get("asset") == "USDT":
                    return float(bal.get("free") or 0)
        except Exception as exc:
            logger.warning("Fetch spot USDT balance failed: %s", exc)
        return 0.0

    def get_account_balances(self) -> dict[str, float]:
        out: dict[str, float] = {}
        try:
            data = self.client.request("GET", "/api/v3/account", signed=True)
            for bal in data.get("balances", []):
                free = float(bal.get("free") or 0)
                locked = float(bal.get("locked") or 0)
                total = free + locked
                if total > 0:
                    out[str(bal.get("asset"))] = total
        except Exception as exc:
            logger.warning("Fetch spot balances failed: %s", exc)
        return out

    def _sync_strategy_state(self) -> None:
        self._strategy._positions = dict(self._positions)
        self._strategy._balance = self.get_balance()

    def _quote_order_qty(self, symbol: str, usdt: float) -> dict[str, Any]:
        return self.client.request(
            "POST",
            "/api/v3/order",
            {
                "symbol": symbol.upper(),
                "side": "BUY",
                "type": "MARKET",
                "quoteOrderQty": round(usdt, 2),
                "newOrderRespType": "FULL",
            },
            signed=True,
        )

    def _clamp_sell_qty(self, symbol: str, quantity: float) -> float:
        """按 LOT_SIZE stepSize 向下取整，避免 -1013 Filter failure: LOT_SIZE。"""
        step, min_qty, _min_notional = self._lot_filters(symbol)
        qty = self._floor_to_step(float(quantity), step)
        if qty < float(min_qty) or qty <= 0:
            return 0.0
        return qty

    def _market_sell_qty(self, symbol: str, quantity: float) -> dict[str, Any]:
        qty = self._clamp_sell_qty(symbol, quantity)
        if qty <= 0:
            raise ValueError(f"{symbol} sell qty below LOT_SIZE after floor ({quantity})")
        return self.client.request(
            "POST",
            "/api/v3/order",
            {
                "symbol": symbol.upper(),
                "side": "SELL",
                "type": "MARKET",
                "quantity": self._fmt_qty(qty),
                "newOrderRespType": "FULL",
            },
            signed=True,
        )

    @staticmethod
    def _fmt_qty(q: float) -> str:
        # 最多 8 位小数，去掉尾零；调用方应已按 stepSize 取整
        s = f"{float(q):.8f}".rstrip("0").rstrip(".")
        return s or "0"

    def _bnb_usdt(self) -> float | None:
        try:
            data = self.client.request(
                "GET", "/api/v3/ticker/price", {"symbol": "BNBUSDT"}, signed=False
            )
            px = float(data.get("price") or 0)
            return px if px > 0 else None
        except Exception:
            return None

    def _parse_fills(self, order: dict[str, Any]):
        """从订单 fills 取真实手续费；base 扣费计入净持仓，USDT/BNB 扣费记现金费。"""
        return parse_spot_order_fills(order, bnb_usdt=self._bnb_usdt())

    def _spot_mark_prices(self, symbols: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        for sym in symbols:
            try:
                data = self.client.request(
                    "GET", "/api/v3/ticker/price", {"symbol": sym}, signed=False
                )
                out[sym] = float(data.get("price") or 0)
            except Exception:
                continue
        return out

    def _free_spot_slot_if_needed(self, signal: TradeSignal, conn: Any) -> bool:
        opens = [p for p in self.get_open_positions() if p.get("status") == "open"]
        # live 持仓以本地镜像为准；与 strategy 同步
        if not opens:
            opens = list(self._strategy.get_open_positions())
        if len(opens) < self.max_open:
            return True
        policy = self._replace_policy
        new_score = float(getattr(signal.score, "total", signal.score) or 0)
        marks = self._spot_mark_prices([str(p["symbol"]) for p in opens])
        marks[signal.symbol] = float(signal.price or marks.get(signal.symbol) or 0)
        for p in opens:
            sym = str(p["symbol"])
            if sym not in marks or marks[sym] <= 0:
                marks[sym] = float(p.get("peak_price") or p.get("entry_price") or 0)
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
                "Skip live spot buy %s: max open (%d/%d) and signal not better",
                signal.symbol,
                len(opens),
                self.max_open,
            )
            return False
        closed = self.manual_close(
            conn,
            int(victim["id"]),
            price=float(marks.get(victim["symbol"]) or 0) or None,
            pct=100.0,
            signal_time=signal.signal_time,
        )
        if not closed:
            logger.info(
                "Skip live spot buy %s: failed to close victim %s",
                signal.symbol,
                victim.get("symbol"),
            )
            return False
        logger.info(
            "Live spot replace closed %s pnl=%+.1f%% for better %s score=%.1f",
            victim.get("symbol"),
            closed.pnl_pct or 0,
            signal.symbol,
            new_score,
        )
        return True

    def on_buy_signal(self, signal: TradeSignal, conn: Any) -> TradeRecord | None:
        if not self.enabled:
            logger.info("Skip live spot buy %s: disabled", signal.symbol)
            return None
        self._sync_strategy_state()
        reason = self._strategy._buy_skip_reason(signal)
        if reason:
            logger.info("Skip live spot buy %s: %s", signal.symbol, reason)
            return None
        if not self._free_spot_slot_if_needed(signal, conn):
            return None

        # 仓位金额：与 paper 同一套 sizing，但不超过交易所可用
        usdt = min(self._strategy._position_size(signal), self.get_balance())
        if usdt < 5:
            logger.info("Skip live spot buy %s: insufficient USDT %.2f", signal.symbol, usdt)
            return None
        try:
            order = self._quote_order_qty(signal.symbol, usdt)
        except Exception as exc:
            logger.warning("Live spot BUY failed %s: %s", signal.symbol, exc)
            return None
        fill = self._parse_fills(order)
        avg, qty, fee = fill.avg_price, fill.net_qty, fill.fee_usdt
        if qty <= 0 or avg <= 0:
            return None
        cost = float(fill.quote_qty or (avg * fill.gross_qty))
        exch_oid = order.get("orderId")
        client_oid = order.get("clientOrderId")
        now = signal.signal_time or datetime.now(timezone.utc)
        pos_id = self.db.insert_position(
            conn,
            {
                "symbol": signal.symbol,
                "market": "spot",
                "entry_price": avg,
                "entry_cost_usdt": cost,
                "quantity": qty,
                "peak_price": avg,
                "entry_time": now.isoformat(),
                "run_id": self.run_id,
                "exchange_order_id": exch_oid,
                "open_fee_usdt": float(fill.fee_cash_usdt or 0.0),
                "exchange": "binance",
            },
        )
        self._positions[pos_id] = {
            "id": pos_id,
            "symbol": signal.symbol,
            "market": "spot",
            "entry_price": avg,
            "entry_cost_usdt": cost,
            "quantity": qty,
            "peak_price": avg,
            "entry_time": now.isoformat(),
            "status": "open",
            "run_id": self.run_id,
            "exchange_order_id": exch_oid,
            "open_fee_usdt": float(fill.fee_cash_usdt or 0.0),
            "exchange": "binance",
        }
        self._strategy._positions = dict(self._positions)
        order_no = make_order_no("buy", signal.symbol, now)
        alert_level = (
            signal.alert_level.value
            if hasattr(signal.alert_level, "value")
            else str(signal.alert_level)
        )
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": self.mode,
                "symbol": signal.symbol,
                "market": "spot",
                "side": "buy",
                "price": avg,
                "quantity": qty,
                "cost_usdt": cost,
                "fee_usdt": fee,
                "alert_type": signal.alert_type,
                "alert_level": alert_level,
                "score": getattr(signal.score, "total", 0),
                "score_breakdown": signal.score.to_dict()
                if hasattr(signal.score, "to_dict")
                else {},
                "signal_time": now.isoformat(),
                "position_id": pos_id,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange_order_id": exch_oid,
                "client_order_id": client_oid,
                "exchange": "binance",
            },
        )
        bal = self.get_balance()
        self._mirror_wallet_snapshot(conn, balance=bal, trade_id=trade_id, event="buy")
        return TradeRecord(
            id=trade_id,
            symbol=signal.symbol,
            side="buy",
            price=avg,
            quantity=qty,
            cost_usdt=cost,
            balance_after=bal,
            position_id=pos_id,
            order_no=order_no,
            fee_usdt=fee,
        )

    def on_sell_signal(
        self, signal: TradeSignal, position_id: int, conn: Any
    ) -> TradeRecord | None:
        return self.manual_close(
            conn, position_id, price=signal.price, pct=100.0, signal_time=signal.signal_time
        )

    def manual_close(
        self,
        conn: Any,
        position_id: int,
        *,
        price: float,
        pct: float = 100.0,
        signal_time: datetime | None = None,
    ) -> TradeRecord | None:
        if not self.enabled:
            return None
        pos = self._positions.get(position_id)
        if not pos or pos.get("status") != "open":
            row = self.db.get_position_by_id(conn, position_id)
            if not row or row["status"] != "open":
                return None
            pos = dict(row)
            self._positions[position_id] = pos
        pct_clamped = max(1.0, min(100.0, float(pct)))
        sell_qty = float(pos["quantity"]) * (pct_clamped / 100.0)
        if sell_qty <= 0:
            return None
        try:
            # _market_sell_qty 内会按 LOT_SIZE stepSize 取整
            order = self._market_sell_qty(pos["symbol"], sell_qty)
        except Exception as exc:
            logger.warning("Live spot SELL failed %s: %s", pos["symbol"], exc)
            return None
        fill = self._parse_fills(order)
        avg, qty, fee = fill.avg_price, fill.gross_qty, fill.fee_usdt
        if qty <= 0:
            return None
        proceeds = float(fill.quote_qty or (avg * qty))
        exch_oid = order.get("orderId")
        client_oid = order.get("clientOrderId")
        entry_cost = float(pos["entry_cost_usdt"]) * (qty / float(pos["quantity"]))
        open_fee_total = float(pos.get("open_fee_usdt") or 0.0)
        open_fee = open_fee_total * (qty / float(pos["quantity"]))
        # 成交回报手续费：卖出费 + 开仓时非 base 现金费；base 扣费已体现在净持仓
        pnl_usdt = proceeds - entry_cost - fee - open_fee
        pnl_pct = (pnl_usdt / entry_cost * 100) if entry_cost else 0.0
        now = signal_time or datetime.now(timezone.utc)
        full = pct_clamped >= 99.99
        if full:
            pos["status"] = "closed"
            self.db.close_position(conn, position_id, now)
        else:
            remain_qty = float(pos["quantity"]) - qty
            remain_cost = float(pos["entry_cost_usdt"]) - entry_cost
            pos["quantity"] = remain_qty
            pos["entry_cost_usdt"] = remain_cost
            pos["open_fee_usdt"] = open_fee_total - open_fee
            self.db.update_position_size(
                conn, position_id, quantity=remain_qty, entry_cost_usdt=remain_cost
            )
            try:
                self.db.update_position_futures_fields(
                    conn, position_id, open_fee_usdt=pos["open_fee_usdt"]
                )
            except Exception:
                pass
        # 盈亏锁仓策略
        self._strategy._lock_buys_after_win(pos["symbol"], pnl_pct)
        self._strategy._lock_buys_after_loss(pos["symbol"], now, pnl_pct)
        self._strategy.persist_locks(conn)
        self._strategy._positions = dict(self._positions)

        order_no = make_order_no("sell", pos["symbol"], now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": self.mode,
                "symbol": pos["symbol"],
                "market": "spot",
                "side": "sell",
                "price": avg,
                "quantity": qty,
                "cost_usdt": proceeds,
                "fee_usdt": fee,
                "alert_type": "MANUAL_CLOSE",
                "alert_level": "A",
                "score": 0.0,
                "score_breakdown": {
                    "exchange": True,
                    "close_pct": pct_clamped,
                    "open_fee_usdt": round(open_fee, 8),
                    "close_fee_usdt": round(fee, 8),
                },
                "signal_time": now.isoformat(),
                "position_id": position_id,
                "pnl_usdt": pnl_usdt,
                "pnl_pct": pnl_pct,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange_order_id": exch_oid,
                "client_order_id": client_oid,
                "exchange": "binance",
            },
        )
        bal = self.get_balance()
        self._mirror_wallet_snapshot(conn, balance=bal, trade_id=trade_id, event="sell")
        return TradeRecord(
            id=trade_id,
            symbol=pos["symbol"],
            side="sell",
            price=avg,
            quantity=qty,
            cost_usdt=proceeds,
            balance_after=bal,
            position_id=position_id,
            pnl_usdt=pnl_usdt,
            pnl_pct=pnl_pct,
            order_no=order_no,
            fee_usdt=fee + open_fee,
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
            price = prices.get(pos["symbol"]) or float(pos["entry_price"])
            if not price or price <= 0:
                continue
            rec = self.manual_close(
                conn, int(pos["id"]), price=price, pct=100.0, signal_time=signal_time
            )
            if rec:
                records.append(rec)
        return records

    def _lot_filters(self, symbol: str) -> tuple[float, float, float]:
        """返回 (step_size, min_qty, min_notional)。"""
        data = self.client.request(
            "GET", "/api/v3/exchangeInfo", {"symbol": str(symbol).upper()}
        )
        symbols = data.get("symbols") if isinstance(data, dict) else None
        info = (symbols or [{}])[0] if symbols else {}
        step = 0.00000001
        min_qty = 0.0
        min_notional = 5.0
        for f in info.get("filters") or []:
            ftype = str(f.get("filterType") or "")
            if ftype == "LOT_SIZE":
                step = float(f.get("stepSize") or step)
                min_qty = float(f.get("minQty") or 0)
            elif ftype in ("NOTIONAL", "MIN_NOTIONAL"):
                min_notional = float(
                    f.get("minNotional") or f.get("notional") or min_notional
                )
        return step, min_qty, min_notional

    @staticmethod
    def _floor_to_step(qty: float, step: float) -> float:
        if step <= 0:
            return qty
        import math

        precision = max(0, min(12, int(round(-math.log10(step)))) if step < 1 else 0)
        floored = math.floor(qty / step + 1e-12) * step
        return float(f"{floored:.{precision}f}")

    def sell_exchange_asset(
        self,
        conn: Any,
        *,
        symbol: str,
        pct: float = 100.0,
        signal_time: datetime | None = None,
    ) -> TradeRecord | None:
        """按交易所 free 余额市价卖出单个现货币（可无本地仓）。"""
        if not self.enabled:
            return None
        symbol = str(symbol).upper()
        asset = symbol[:-4] if symbol.endswith("USDT") else symbol
        pct_clamped = max(1.0, min(100.0, float(pct)))
        try:
            data = self.client.request("GET", "/api/v3/account", signed=True)
        except Exception as exc:
            logger.warning("sell_exchange_asset account fetch failed: %s", exc)
            return None
        free = 0.0
        for bal in data.get("balances", []) or []:
            if str(bal.get("asset") or "").upper() == asset:
                free = float(bal.get("free") or 0)
                break
        qty_raw = free * (pct_clamped / 100.0)
        if qty_raw <= 0:
            return None
        try:
            step, min_qty, min_notional = self._lot_filters(symbol)
            qty = self._floor_to_step(qty_raw, step)
            if qty < min_qty or qty <= 0:
                return None
            order = self._market_sell_qty(symbol, qty)
        except Exception as exc:
            logger.warning("sell_exchange_asset SELL %s failed: %s", symbol, exc)
            return None
        fill = self._parse_fills(order)
        avg, sold_qty, fee = fill.avg_price, fill.gross_qty, fill.fee_usdt
        if sold_qty <= 0:
            return None
        proceeds = float(fill.quote_qty or (avg * sold_qty))
        now = signal_time or datetime.now(timezone.utc)
        order_no = make_order_no("sell", symbol, now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": self.mode,
                "symbol": symbol,
                "market": "spot",
                "side": "sell",
                "price": avg,
                "quantity": sold_qty,
                "cost_usdt": proceeds,
                "fee_usdt": fee,
                "alert_type": "EXCHANGE_CLOSE",
                "alert_level": "A",
                "score": 0.0,
                "score_breakdown": {"exchange_only": True, "close_pct": pct_clamped},
                "signal_time": now.isoformat(),
                "position_id": None,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange_order_id": order.get("orderId"),
                "client_order_id": order.get("clientOrderId"),
                "exchange": "binance"
            },
        )
        bal = self.get_balance()
        self._mirror_wallet_snapshot(conn, balance=bal, trade_id=trade_id, event="sell")
        return TradeRecord(
            id=trade_id,
            symbol=symbol,
            side="sell",
            price=avg,
            quantity=sold_qty,
            cost_usdt=proceeds,
            balance_after=bal,
            order_no=order_no,
            fee_usdt=fee,
        )

    def liquidate_exchange_free_assets(
        self,
        conn: Any,
        *,
        signal_time: datetime | None = None,
        min_notional_usdt: float = 5.0,
        skip_symbols: set[str] | None = None,
    ) -> tuple[list[TradeRecord], list[dict[str, Any]]]:
        """市价卖掉交易所现货账户里所有非 USDT 的 free 余额（本地无仓也会卖）。

        用于「本地已清、币安仍有币」的一键平仓补全。
        """
        if not self.enabled:
            return [], [{"symbol": "*", "error": "spot executor disabled"}]
        skip = {s.upper() for s in (skip_symbols or set())}
        closed: list[TradeRecord] = []
        failed: list[dict[str, Any]] = []
        try:
            data = self.client.request("GET", "/api/v3/account", signed=True)
        except Exception as exc:
            return [], [{"symbol": "*", "error": f"account fetch failed: {exc}"}]

        now = signal_time or datetime.now(timezone.utc)
        for bal in data.get("balances", []) or []:
            asset = str(bal.get("asset") or "").upper()
            if not asset or asset == "USDT":
                continue
            free = float(bal.get("free") or 0)
            if free <= 0:
                continue
            symbol = f"{asset}USDT"
            if symbol in skip:
                continue
            try:
                step, min_qty, min_notional = self._lot_filters(symbol)
                qty = self._floor_to_step(free, step)
                if qty < min_qty or qty <= 0:
                    failed.append(
                        {"symbol": symbol, "error": f"qty below lot size ({qty})"}
                    )
                    continue
                # 粗估名义：用 bookTicker 中间价
                try:
                    tick = self.client.request(
                        "GET", "/api/v3/ticker/bookTicker", {"symbol": symbol}
                    )
                    bid = float(tick.get("bidPrice") or 0)
                    ask = float(tick.get("askPrice") or 0)
                    px = ((bid + ask) / 2) if bid and ask else (bid or ask)
                except Exception:
                    px = 0.0
                notional = qty * px if px > 0 else 0.0
                floor_notional = max(float(min_notional_usdt), float(min_notional or 0))
                if px > 0 and notional < floor_notional:
                    failed.append(
                        {
                            "symbol": symbol,
                            "error": f"dust notional {notional:.4f} < {floor_notional}",
                        }
                    )
                    continue
                order = self._market_sell_qty(symbol, qty)
                fill = self._parse_fills(order)
                avg, sold_qty, fee = fill.avg_price, fill.gross_qty, fill.fee_usdt
                if sold_qty <= 0:
                    failed.append({"symbol": symbol, "error": "empty fill"})
                    continue
                proceeds = float(fill.quote_qty or (avg * sold_qty))
                exch_oid = order.get("orderId")
                client_oid = order.get("clientOrderId")
                order_no = make_order_no("sell", symbol, now)
                trade_id = self.db.insert_trade(
                    conn,
                    {
                        "mode": self.mode,
                        "symbol": symbol,
                        "market": "spot",
                        "side": "sell",
                        "price": avg,
                        "quantity": sold_qty,
                        "cost_usdt": proceeds,
                        "fee_usdt": fee,
                        "alert_type": "EXCHANGE_LIQUIDATE",
                        "alert_level": "A",
                        "score": 0.0,
                        "score_breakdown": {"exchange_only": True},
                        "signal_time": now.isoformat(),
                        "position_id": None,
                        "pnl_usdt": None,
                        "pnl_pct": None,
                        "run_id": self.run_id,
                        "order_no": order_no,
                        "exchange_order_id": exch_oid,
                        "client_order_id": client_oid,
                "exchange": "binance"
            },
                )
                bal_usdt = self.get_balance()
                self._mirror_wallet_snapshot(
                    conn, balance=bal_usdt, trade_id=trade_id, event="sell"
                )
                closed.append(
                    TradeRecord(
                        id=trade_id,
                        symbol=symbol,
                        side="sell",
                        price=avg,
                        quantity=sold_qty,
                        cost_usdt=proceeds,
                        balance_after=bal_usdt,
                        position_id=None,
                        order_no=order_no,
                        fee_usdt=fee,
                    )
                )
                logger.info(
                    "Exchange liquidate SELL %s qty=%s proceeds=%.2f",
                    symbol,
                    sold_qty,
                    proceeds,
                )
            except Exception as exc:
                logger.warning("Exchange liquidate SELL %s failed: %s", symbol, exc)
                failed.append({"symbol": symbol, "error": str(exc)})
        return closed, failed

    def update_peak(self, position_id: int, price: float, conn: Any | None = None) -> None:
        pos = self._positions.get(position_id)
        if pos and pos["status"] == "open":
            pos["peak_price"] = max(float(pos["peak_price"]), price)
            if conn is not None:
                self.db.update_position_peak(conn, position_id, pos["peak_price"])

    def run_stale_cleanup(
        self,
        conn: Any,
        now: datetime,
        rest: Any,
        root_config: dict[str, Any],
    ) -> list[TradeRecord]:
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
            rec = self.manual_close(
                conn, int(pos["id"]), price=price, pct=100.0, signal_time=now
            )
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

    def persist_locks(self, conn: Any) -> None:
        self._strategy.persist_locks(conn)

    def deposit(self, conn: Any, amount: float) -> float:
        raise ValueError("币安模拟盘请在官网 Demo Trading 重置/充值余额，本地不支持充提")

    def withdraw(self, conn: Any, amount: float) -> float:
        raise ValueError("币安模拟盘请在官网 Demo Trading 操作余额，本地不支持充提")

    def sync_spot_balance(self, balance: float | None = None) -> None:
        return

    def _mirror_wallet_snapshot(
        self,
        conn: Any,
        *,
        balance: float,
        trade_id: int | None = None,
        event: str = "mark",
    ) -> None:
        """把交易所现货可用 USDT 写入本地快照，供只读 API / 曲线使用。"""
        try:
            self.db.insert_account_snapshot(
                conn,
                timestamp=datetime.now(timezone.utc),
                balance_usdt=float(balance),
                event=event,
                trade_id=trade_id,
                run_id=self.run_id,
                wallet="spot",
            )
        except Exception as exc:
            logger.warning("Mirror spot wallet snapshot failed: %s", exc)
