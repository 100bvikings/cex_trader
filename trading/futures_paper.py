"""USDT-M 永续纸面盘 — Hedge Mode（可同时 LONG/SHORT）。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from trading.funding import funding_payment_usdt
from trading.futures_fees import (
    PositionSide,
    close_realized_pnl,
    default_leverage,
    estimate_liquidation_price,
    fee_on_notional,
    futures_fee_rate,
    maintenance_margin_rate,
    notional_usdt,
    unrealized_pnl_futures,
)
from trading.models import TradeRecord
from trading.order_no import make_order_no
from trading.position_slots import load_replace_policy, try_free_slot_for_better_signal
from trading.wallets import DualWalletLedger

logger = logging.getLogger(__name__)


class PaperFuturesExecutor:
    mode = "paper_futures"
    market = "usdt_m"

    def __init__(
        self,
        config: dict[str, Any],
        db: Any,
        wallets: DualWalletLedger,
        *,
        run_id: str = "live",
    ) -> None:
        self.config = config
        self.db = db
        self.wallets = wallets
        self.run_id = run_id
        self._positions: dict[int, dict[str, Any]] = {}
        self.reload_config(config)

    def reload_config(self, config: dict[str, Any]) -> None:
        self.config = config
        fut = config.get("trading", {}).get("futures_paper", {})
        self.enabled = bool(fut.get("enabled", True))
        self.fee_rate = futures_fee_rate(config, role="taker")
        self.maker_fee_rate = futures_fee_rate(config, role="maker")
        self.default_leverage = default_leverage(config)
        self.margin_type = str(fut.get("margin_type", "ISOLATED")).upper()
        self.mmr = maintenance_margin_rate(config)
        self.max_open = int(fut.get("max_open_positions", 5))
        self.fixed_margin_usdt = float(fut.get("fixed_margin_usdt", 50))
        from trading.futures_size import futures_notional_bounds

        self.min_notional_usdt, self.max_notional_usdt = futures_notional_bounds(config)
        self.funding_enabled = bool(fut.get("funding_enabled", True))
        self._replace_policy = load_replace_policy(config)

    def restore_from_db(self, conn: Any) -> None:
        rows = self.db.get_open_positions(conn, self.run_id, market="usdt_m")
        self._positions = {}
        for row in rows:
            self._positions[int(row["id"])] = dict(row)

    def get_wallet_balance(self) -> float:
        return self.wallets.get("usdt_m")

    def get_open_positions(self) -> list[dict[str, Any]]:
        return [p for p in self._positions.values() if p.get("status") == "open"]

    def _open_count(self) -> int:
        return len(self.get_open_positions())

    def _find_open(self, symbol: str, side: PositionSide) -> dict[str, Any] | None:
        for p in self.get_open_positions():
            if p["symbol"] == symbol and str(p.get("position_side") or "").upper() == side:
                return p
        return None

    def _free_futures_slot_if_needed(
        self,
        conn: Any,
        *,
        symbol: str,
        price: float,
        score: float,
        signal_time: datetime | None,
    ) -> bool:
        opens = self.get_open_positions()
        if len(opens) < self.max_open:
            return True
        policy = getattr(self, "_replace_policy", None) or load_replace_policy(self.config)
        marks = {str(p["symbol"]): float(p.get("entry_price") or 0) for p in opens}
        marks[symbol] = float(price)
        # 用当前开仓价作为统一标记估算（纸面无实时行情时）
        for p in opens:
            marks[str(p["symbol"])] = float(price if p["symbol"] == symbol else p.get("entry_price") or 0)
        victim = try_free_slot_for_better_signal(
            positions=opens,
            max_open=self.max_open,
            new_score=float(score or 0),
            mark_prices=marks,
            market="usdt_m",
            policy=policy,
            db=self.db,
            conn=conn,
        )
        if not victim:
            logger.info(
                "Skip futures open %s: max open (%d/%d) and signal not better",
                symbol,
                len(opens),
                self.max_open,
            )
            return False
        closed = self.close_position(
            conn,
            int(victim["id"]),
            price=float(marks.get(victim["symbol"]) or price),
            pct=100.0,
            signal_time=signal_time,
            alert_type="FUT_REPLACE_SLOT",
        )
        if not closed:
            return False
        logger.info(
            "Paper futures replace closed %s for better %s score=%.1f",
            victim.get("symbol"),
            symbol,
            float(score or 0),
        )
        return True

    def open_position(
        self,
        conn: Any,
        *,
        symbol: str,
        side: PositionSide,
        price: float,
        margin_usdt: float | None = None,
        leverage: int | None = None,
        signal_time: datetime | None = None,
        alert_type: str = "MANUAL_OPEN",
        alert_level: str = "A",
        score: float = 0.0,
    ) -> TradeRecord | None:
        if not self.enabled:
            logger.info("Skip futures open %s: futures_paper disabled", symbol)
            return None
        if price <= 0:
            return None
        if self._find_open(symbol, side):
            logger.info("Skip futures open %s %s: already open", symbol, side)
            return None
        if not self._free_futures_slot_if_needed(
            conn, symbol=symbol, price=price, score=score, signal_time=signal_time
        ):
            return None

        lev = max(1, int(leverage or self.default_leverage))
        margin = float(margin_usdt if margin_usdt is not None else self.fixed_margin_usdt)
        if margin <= 0:
            return None
        from trading.futures_size import apply_futures_notional_bounds

        sized = apply_futures_notional_bounds(
            margin_usdt=margin,
            leverage=lev,
            min_notional_usdt=self.min_notional_usdt,
            max_notional_usdt=self.max_notional_usdt,
        )
        if sized is None:
            logger.info(
                "Skip futures open %s %s: notional below hard min %.0f "
                "(margin=%.2f lev=%dx)",
                symbol,
                side,
                self.min_notional_usdt,
                margin,
                lev,
            )
            return None
        margin, notional = sized
        qty = notional / price
        fee = fee_on_notional(notional, self.fee_rate)
        need = margin + fee
        if self.wallets.get("usdt_m") < need:
            raise ValueError(
                f"insufficient futures wallet ({self.wallets.get('usdt_m'):.2f} < {need:.2f})"
            )

        now = signal_time or datetime.now(timezone.utc)
        liq = estimate_liquidation_price(
            side=side, entry_price=price, leverage=lev, mmr=self.mmr
        )
        # 开仓：冻结保证金 + 扣手续费
        self.wallets.apply_delta(conn, "usdt_m", -need, event="futures_open", timestamp=now)

        peak = price
        trough = price
        pos_id = self.db.insert_position(
            conn,
            {
                "symbol": symbol,
                "market": self.market,
                "entry_price": price,
                "entry_cost_usdt": margin,  # 合约语义：占用保证金
                "quantity": qty,
                "peak_price": peak,
                "entry_time": now.isoformat(),
                "run_id": self.run_id,
                "position_side": side,
                "leverage": lev,
                "margin_type": self.margin_type,
                "margin_usdt": margin,
                "liquidation_price": liq,
                "funding_paid_usdt": 0.0,
                "trough_price": trough,
                "open_fee_usdt": fee,
                "exchange": "binance"
            },
        )
        self._positions[pos_id] = {
            "id": pos_id,
            "symbol": symbol,
            "market": self.market,
            "entry_price": price,
            "entry_cost_usdt": margin,
            "quantity": qty,
            "peak_price": peak,
            "trough_price": trough,
            "entry_time": now.isoformat(),
            "status": "open",
            "position_side": side,
            "leverage": lev,
            "margin_type": self.margin_type,
            "margin_usdt": margin,
            "liquidation_price": liq,
            "funding_paid_usdt": 0.0,
            "open_fee_usdt": fee,
            "run_id": self.run_id,
        }

        trade_side = "open_long" if side == "LONG" else "open_short"
        order_no = make_order_no(trade_side, symbol, now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": "paper",
                "symbol": symbol,
                "market": self.market,
                "side": trade_side,
                "price": price,
                "quantity": qty,
                "cost_usdt": margin,
                "fee_usdt": fee,
                "alert_type": alert_type,
                "alert_level": alert_level,
                "score": score,
                "score_breakdown": {
                    "leverage": lev,
                    "notional": notional,
                    "position_side": side,
                },
                "signal_time": now.isoformat(),
                "position_id": pos_id,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange": "binance"
            },
        )
        return TradeRecord(
            id=trade_id,
            symbol=symbol,
            side=trade_side,
            price=price,
            quantity=qty,
            cost_usdt=margin,
            balance_after=self.wallets.get("usdt_m"),
            position_id=pos_id,
            order_no=order_no,
            fee_usdt=fee,
        )

    def close_position(
        self,
        conn: Any,
        position_id: int,
        *,
        price: float,
        pct: float = 100.0,
        signal_time: datetime | None = None,
        alert_type: str = "MANUAL_CLOSE",
    ) -> TradeRecord | None:
        pos = self._positions.get(position_id)
        if not pos or pos.get("status") != "open":
            row = self.db.get_position_by_id(conn, position_id)
            if not row or row["status"] != "open" or row["market"] != self.market:
                return None
            pos = dict(row)
            self._positions[position_id] = pos

        if price <= 0:
            return None
        side = str(pos.get("position_side") or "LONG").upper()
        if side not in ("LONG", "SHORT"):
            side = "LONG"
        pct_clamped = max(1.0, min(100.0, float(pct)))
        ratio = pct_clamped / 100.0
        total_qty = float(pos["quantity"])
        total_margin = float(pos.get("margin_usdt") or pos["entry_cost_usdt"])
        open_fee_total = float(pos.get("open_fee_usdt") or 0.0)
        sell_qty = total_qty * ratio
        sell_margin = total_margin * ratio
        open_fee = open_fee_total * ratio
        if sell_qty <= 0:
            return None

        now = signal_time or datetime.now(timezone.utc)
        close_notional = notional_usdt(sell_qty, price)
        close_fee = fee_on_notional(close_notional, self.fee_rate)
        pnl_usdt, pnl_pct = close_realized_pnl(
            side=side,  # type: ignore[arg-type]
            entry_price=float(pos["entry_price"]),
            exit_price=price,
            quantity=sell_qty,
            fee_open_usdt=open_fee,
            fee_close_usdt=close_fee,
        )
        # 释放保证金 + 实现盈亏 - 平仓手续费（开仓费已在开仓时从钱包扣除）
        # 开仓时扣了 margin+open_fee；平仓归还 margin，再加减 gross pnl，再扣 close_fee
        # close_realized_pnl 已含双边手续费，故钱包变动 = +margin + gross - close_fee
        # 而 gross - open_fee - close_fee = pnl => wallet delta = margin + pnl + open_fee
        wallet_delta = sell_margin + pnl_usdt + open_fee
        self.wallets.apply_delta(
            conn, "usdt_m", wallet_delta, event="futures_close", timestamp=now
        )

        full_close = pct_clamped >= 99.99
        if full_close:
            pos["status"] = "closed"
            self.db.close_position(conn, position_id, now)
        else:
            pos["quantity"] = total_qty - sell_qty
            pos["margin_usdt"] = total_margin - sell_margin
            pos["entry_cost_usdt"] = pos["margin_usdt"]
            pos["open_fee_usdt"] = open_fee_total - open_fee
            self.db.update_position_size(
                conn,
                position_id,
                quantity=pos["quantity"],
                entry_cost_usdt=pos["entry_cost_usdt"],
            )
            self.db.update_position_futures_fields(
                conn,
                position_id,
                margin_usdt=pos["margin_usdt"],
                open_fee_usdt=pos["open_fee_usdt"],
            )

        trade_side = "close_long" if side == "LONG" else "close_short"
        order_no = make_order_no(trade_side, pos["symbol"], now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": "paper",
                "symbol": pos["symbol"],
                "market": self.market,
                "side": trade_side,
                "price": price,
                "quantity": sell_qty,
                "cost_usdt": sell_margin,
                "fee_usdt": close_fee,
                "alert_type": alert_type,
                "alert_level": "A",
                "score": 0.0,
                "score_breakdown": {"manual": alert_type == "MANUAL_CLOSE", "close_pct": pct_clamped},
                "signal_time": now.isoformat(),
                "position_id": position_id,
                "pnl_usdt": pnl_usdt,
                "pnl_pct": pnl_pct,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange": "binance"
            },
        )
        return TradeRecord(
            id=trade_id,
            symbol=pos["symbol"],
            side=trade_side,
            price=price,
            quantity=sell_qty,
            cost_usdt=sell_margin,
            balance_after=self.wallets.get("usdt_m"),
            position_id=position_id,
            pnl_usdt=pnl_usdt,
            pnl_pct=pnl_pct,
            order_no=order_no,
            fee_usdt=close_fee,
        )

    def close_all(
        self,
        conn: Any,
        prices: dict[str, float],
        *,
        signal_time: datetime | None = None,
    ) -> list[TradeRecord]:
        records: list[TradeRecord] = []
        now = signal_time or datetime.now(timezone.utc)
        for pos in list(self.get_open_positions()):
            sym = pos["symbol"]
            px = prices.get(sym)
            if not px or px <= 0:
                continue
            rec = self.close_position(
                conn,
                int(pos["id"]),
                price=float(px),
                pct=100.0,
                signal_time=now,
                alert_type="CLOSE_ALL",
            )
            if rec:
                records.append(rec)
        return records

    def mark_unrealized(self, pos: dict[str, Any], mark_price: float) -> dict[str, Any]:
        side = str(pos.get("position_side") or "LONG").upper()
        if side not in ("LONG", "SHORT"):
            side = "LONG"
        pnl_usdt, pnl_pct = unrealized_pnl_futures(
            side=side,  # type: ignore[arg-type]
            entry_price=float(pos["entry_price"]),
            mark_price=mark_price,
            quantity=float(pos["quantity"]),
        )
        notional = abs(float(pos["quantity"]) * mark_price)
        out = dict(pos)
        out["mark_price"] = mark_price
        out["value_usdt"] = round(notional, 2)
        out["pnl_usdt"] = round(pnl_usdt, 2)
        out["pnl_pct"] = round(pnl_pct, 2)
        return out

    def update_extremes(
        self,
        conn: Any,
        position_id: int,
        *,
        mark_price: float,
    ) -> None:
        pos = self._positions.get(position_id)
        if not pos or pos.get("status") != "open":
            return
        mark = float(mark_price)
        peak = float(pos.get("peak_price") or pos["entry_price"])
        trough = float(pos.get("trough_price") or pos["entry_price"])
        changed = False
        if mark > peak:
            pos["peak_price"] = mark
            self.db.update_position_peak(conn, position_id, mark)
            changed = True
        if mark < trough:
            pos["trough_price"] = mark
            self.db.update_position_trough(conn, position_id, mark)
            changed = True
        if changed:
            logger.debug("Updated extremes pos=%s peak=%s trough=%s", position_id, pos.get("peak_price"), pos.get("trough_price"))

    def settle_funding(
        self,
        conn: Any,
        *,
        rates: dict[str, float],
        mark_prices: dict[str, float],
        timestamp: datetime | None = None,
        slot_key: str | None = None,
    ) -> list[dict[str, Any]]:
        """按标记价名义对本结算资金费；rates 为 symbol→funding_rate。"""
        if not self.funding_enabled:
            return []
        now = timestamp or datetime.now(timezone.utc)
        results: list[dict[str, Any]] = []
        for pos in list(self.get_open_positions()):
            sym = pos["symbol"]
            rate = rates.get(sym)
            mark = mark_prices.get(sym)
            if rate is None or mark is None or mark <= 0:
                continue
            side = str(pos.get("position_side") or "LONG").upper()
            if side not in ("LONG", "SHORT"):
                side = "LONG"
            payment = funding_payment_usdt(
                side=side,  # type: ignore[arg-type]
                quantity=float(pos["quantity"]),
                mark_price=float(mark),
                funding_rate=float(rate),
            )
            if abs(payment) < 1e-12:
                continue
            # 从钱包扣/发；同时累加 funding_paid_usdt
            try:
                self.wallets.apply_delta(
                    conn,
                    "usdt_m",
                    -payment,
                    event="funding",
                    timestamp=now,
                )
            except ValueError:
                # 余额不足时仍记负债式扣减到 0，并强制记录
                bal = self.wallets.get("usdt_m")
                if bal > 0 and payment > 0:
                    self.wallets.apply_delta(
                        conn, "usdt_m", -bal, event="funding", timestamp=now
                    )
                    payment = bal
                else:
                    continue
            paid = float(pos.get("funding_paid_usdt") or 0) + payment
            pos["funding_paid_usdt"] = paid
            self.db.update_position_futures_fields(
                conn, int(pos["id"]), funding_paid_usdt=paid
            )
            results.append(
                {
                    "position_id": int(pos["id"]),
                    "symbol": sym,
                    "side": side,
                    "funding_rate": float(rate),
                    "payment_usdt": round(payment, 8),
                    "slot": slot_key,
                }
            )
            logger.info(
                "Funding settle %s %s rate=%s payment=%+.6f slot=%s",
                sym,
                side,
                rate,
                payment,
                slot_key,
            )
        return results
