"""币安 USDT-M 执行（默认 Demo Trading；手续费/资金费由交易所结算）。"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

from trading.binance_signed import (
    BinanceSignedClient,
    demo_futures_base_url,
    resolve_demo_credentials,
)
from trading.exchange_fees import parse_futures_order_with_trades
from trading.futures_fees import (
    PositionSide,
    estimate_liquidation_price,
    maintenance_margin_rate,
    unrealized_pnl_futures,
)
from trading.models import TradeRecord
from trading.mode_util import is_binance_demo, trading_mode
from trading.order_no import make_order_no
from trading.position_slots import load_replace_policy, try_free_slot_for_better_signal

logger = logging.getLogger(__name__)


class LiveFuturesExecutor:
    """Hedge Mode 市价开平；本地 DB 镜像仓位；手续费取自 userTrades 成交回报。"""

    mode = "binance_demo"
    market = "usdt_m"

    def __init__(
        self,
        config: dict[str, Any],
        db: Any | None = None,
        wallets: Any | None = None,
        *,
        run_id: str = "live",
    ) -> None:
        self.db = db
        self.wallets = wallets  # demo 模式下不用于扣款，仅兼容接口
        self.run_id = run_id
        self._positions: dict[int, dict[str, Any]] = {}
        self._opening: set[tuple[str, str]] = set()
        self._client: BinanceSignedClient | None = None
        self._hedge_ensured = False
        self.reload_config(config)

    def reload_config(self, config: dict[str, Any]) -> None:
        self.config = config
        trading = config.get("trading", {})
        fut = trading.get("futures_paper", {})
        live = trading.get("live", {})
        mode = trading_mode(config)

        # binance_demo：默认启用；live 需显式开关
        if mode == "binance_demo":
            self.enabled = bool(fut.get("enabled", True)) and bool(
                live.get("usdt_m_enabled", True)
            )
        elif mode == "live":
            self.enabled = bool(live.get("enabled")) and bool(live.get("usdt_m_enabled"))
            confirm = str(live.get("require_env_confirm") or "")
            if self.enabled and confirm:
                import os

                key, _, expect = confirm.partition("=")
                if os.environ.get(key) != expect:
                    logger.warning("Live futures disabled: missing env confirm %s", confirm)
                    self.enabled = False
        else:
            self.enabled = False

        # 资金费由交易所结算，本地循环跳过
        self.funding_enabled = False
        self.default_leverage = int(fut.get("default_leverage", 5))
        self.margin_type = str(fut.get("margin_type", "ISOLATED")).upper()
        self.mmr = maintenance_margin_rate(config)
        self.max_open = int(fut.get("max_open_positions", 5))
        self.fixed_margin_usdt = float(fut.get("fixed_margin_usdt", 50))
        from trading.futures_size import futures_notional_bounds

        self.min_notional_usdt, self.max_notional_usdt = futures_notional_bounds(config)
        self._replace_policy = load_replace_policy(config)

        import os

        if mode == "live":
            key = os.environ.get("BINANCE_API_KEY", "").strip()
            secret = os.environ.get("BINANCE_API_SECRET", "").strip()
            base = str(
                config.get("binance", {}).get("futures_base_url") or "https://fapi.binance.com"
            )
        else:
            key, secret = resolve_demo_credentials()
            base = demo_futures_base_url()

        delay = float(config.get("binance", {}).get("request_delay", 0.05))
        if self._client:
            self._client.close()
        self._client = BinanceSignedClient(
            api_key=key,
            api_secret=secret,
            base_url=base.rstrip("/"),
            request_delay=delay,
        )
        self._hedge_ensured = False
        self.mode = "binance_demo" if is_binance_demo(config) else "live_futures"

    @property
    def client(self) -> BinanceSignedClient:
        assert self._client is not None
        return self._client

    def _exchange_position(self, symbol: str, side: PositionSide) -> dict[str, Any] | None:
        """交易所该方向持仓。查询失败返回 None，调用方不得再开仓。"""
        try:
            rows = self.client.request(
                "GET",
                "/fapi/v2/positionRisk",
                {"symbol": str(symbol).upper()},
                signed=True,
            )
        except Exception as exc:
            logger.warning("Fetch exchange position failed %s: %s", symbol, exc)
            return None
        held_qty = 0.0
        entry = 0.0
        mark = 0.0
        leverage = None
        margin = 0.0
        liq = None
        margin_type = None
        for row in rows if isinstance(rows, list) else []:
            if str(row.get("symbol") or "").upper() != str(symbol).upper():
                continue
            amt = float(row.get("positionAmt") or 0)
            pos_side = str(row.get("positionSide") or "BOTH").upper()
            if pos_side == "BOTH":
                row_side = "LONG" if amt > 0 else "SHORT"
            else:
                row_side = pos_side
            if row_side != side or abs(amt) <= 0:
                continue
            held_qty += abs(amt)
            entry = float(row.get("entryPrice") or 0) or entry
            mark = float(row.get("markPrice") or 0) or mark
            leverage = int(float(row.get("leverage") or 0) or 0) or leverage
            margin = float(row.get("isolatedMargin") or row.get("initialMargin") or 0) or margin
            liq = float(row.get("liquidationPrice") or 0) or liq
            margin_type = str(row.get("marginType") or "").upper() or margin_type
        return {
            "quantity": held_qty,
            "entry_price": entry,
            "mark_price": mark,
            "leverage": leverage,
            "margin_usdt": margin,
            "liquidation_price": liq,
            "margin_type": margin_type,
        }

    def exchange_holds(self, symbol: str, side: PositionSide = "LONG") -> bool:
        """交易所已有该方向仓，或持仓查询失败时，禁止再开新仓。"""
        pos = self._exchange_position(symbol, side)
        return pos is None or float(pos.get("quantity") or 0) > 0

    def _adopt_exchange_position(
        self,
        conn: Any,
        *,
        symbol: str,
        side: PositionSide,
        exchange_pos: dict[str, Any],
    ) -> None:
        """本地没有记录、交易所已有仓时，先写入镜像，避免下一次信号继续加仓。"""
        qty = float(exchange_pos.get("quantity") or 0)
        entry = float(exchange_pos.get("entry_price") or exchange_pos.get("mark_price") or 0)
        if qty <= 0 or entry <= 0 or self.db is None:
            return
        lev = int(exchange_pos.get("leverage") or self.default_leverage or 1)
        margin = float(exchange_pos.get("margin_usdt") or 0) or (qty * entry) / max(1, lev)
        now = datetime.now(timezone.utc).isoformat()
        pos_id = self.db.insert_position(
            conn,
            {
                "symbol": str(symbol).upper(),
                "market": self.market,
                "entry_price": entry,
                "entry_cost_usdt": margin,
                "quantity": qty,
                "peak_price": float(exchange_pos.get("mark_price") or entry),
                "trough_price": float(exchange_pos.get("mark_price") or entry),
                "status": "open",
                "entry_time": now,
                "run_id": self.run_id,
                "position_side": side,
                "leverage": lev,
                "margin_type": exchange_pos.get("margin_type") or self.margin_type,
                "margin_usdt": margin,
                "liquidation_price": exchange_pos.get("liquidation_price"),
                "exchange": "binance",
            },
        )
        self._positions[pos_id] = {
            "id": pos_id,
            "symbol": str(symbol).upper(),
            "market": self.market,
            "entry_price": entry,
            "quantity": qty,
            "status": "open",
            "position_side": side,
            "run_id": self.run_id,
        }
        logger.warning(
            "Adopted exchange position %s %s qty=%s without a new order",
            symbol,
            side,
            qty,
        )

    def restore_from_db(self, conn: Any) -> None:
        if self.db is None:
            return
        rows = self.db.get_open_positions(conn, self.run_id, market="usdt_m")
        self._positions = {int(r["id"]): dict(r) for r in rows}

    def get_wallet_balance(self) -> float:
        """合约钱包可用 USDT（availableBalance）。"""
        try:
            data = self.client.request("GET", "/fapi/v2/balance", signed=True)
            for row in data if isinstance(data, list) else []:
                if row.get("asset") == "USDT":
                    return float(row.get("availableBalance") or row.get("balance") or 0)
        except Exception as exc:
            logger.warning("Fetch futures USDT balance failed: %s", exc)
        return 0.0

    def get_wallet_equity(self) -> float:
        try:
            data = self.client.request("GET", "/fapi/v2/account", signed=True)
            return float(data.get("totalWalletBalance") or 0)
        except Exception as exc:
            logger.warning("Fetch futures equity failed: %s", exc)
            return self.get_wallet_balance()

    def get_open_positions(self) -> list[dict[str, Any]]:
        return [p for p in self._positions.values() if p.get("status") == "open"]

    def _open_count(self) -> int:
        return len(self.get_open_positions())

    def _find_open(self, symbol: str, side: PositionSide) -> dict[str, Any] | None:
        for p in self.get_open_positions():
            if p["symbol"] == symbol and str(p.get("position_side") or "").upper() == side:
                return p
        return None

    def _futures_mark_prices(self, symbols: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}
        for sym in symbols:
            try:
                data = self.client.request(
                    "GET", "/fapi/v1/ticker/price", {"symbol": sym}, signed=False
                )
                out[sym] = float(data.get("price") or 0)
            except Exception:
                continue
        return out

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
        marks = self._futures_mark_prices([str(p["symbol"]) for p in opens])
        marks[symbol] = float(price or marks.get(symbol) or 0)
        for p in opens:
            sym = str(p["symbol"])
            if sym not in marks or marks[sym] <= 0:
                marks[sym] = float(p.get("entry_price") or 0)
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
            logger.info(
                "Skip futures open %s: failed to close victim %s",
                symbol,
                victim.get("symbol"),
            )
            return False
        logger.info(
            "Futures replace closed %s %s pnl=%+.1f%% for better %s score=%.1f",
            victim.get("position_side"),
            victim.get("symbol"),
            closed.pnl_pct or 0,
            symbol,
            float(score or 0),
        )
        return True

    def _ensure_hedge_mode(self) -> None:
        if self._hedge_ensured:
            return
        try:
            self.client.request(
                "POST",
                "/fapi/v1/positionSide/dual",
                {"dualSidePosition": "true"},
                signed=True,
            )
        except Exception as exc:
            # 已是 hedge 时常见报错，忽略
            msg = str(exc)
            if "No need to change" not in msg and "-4059" not in msg:
                logger.debug("Set hedge mode: %s", exc)
        self._hedge_ensured = True

    def set_leverage(self, symbol: str, leverage: int | None = None) -> dict[str, Any]:
        lev = max(1, int(leverage or self.default_leverage))
        return self.client.request(
            "POST",
            "/fapi/v1/leverage",
            {"symbol": symbol.upper(), "leverage": lev},
            signed=True,
        )

    def set_margin_type(self, symbol: str, margin_type: str | None = None) -> dict[str, Any]:
        mt = (margin_type or self.margin_type).upper()
        try:
            return self.client.request(
                "POST",
                "/fapi/v1/marginType",
                {"symbol": symbol.upper(), "marginType": mt},
                signed=True,
            )
        except Exception as exc:
            msg = str(exc)
            # Demo/已设置/仅支持全仓等：不阻断开仓
            if any(
                x in msg
                for x in (
                    "No need to change",
                    "-4046",
                    "-4048",
                    "-4168",
                    "-4169",
                    "400 Bad Request",
                    "400 ",
                )
            ):
                logger.info("set_margin_type %s ignored: %s", symbol, msg[:180])
                return {"msg": "ignored", "marginType": mt, "error": msg[:180]}
            raise

    def _fetch_futures_symbol_row(self, symbol: str) -> dict[str, Any]:
        """从当前执行端（Demo/实盘）exchangeInfo 取 symbol 行；缺失返回 {}。"""
        sym = str(symbol).upper()
        row_cache = getattr(self, "_symbol_row_cache", None)
        if row_cache is None:
            self._symbol_row_cache = {}
            row_cache = self._symbol_row_cache
        if sym in row_cache:
            return row_cache[sym]

        data = self.client.request(
            "GET",
            "/fapi/v1/exchangeInfo",
            {"symbol": sym},
            signed=False,
        )
        symbols = data.get("symbols") if isinstance(data, dict) else None
        info: dict[str, Any] = {}
        for row in symbols or []:
            if str(row.get("symbol") or "").upper() == sym:
                info = row if isinstance(row, dict) else {}
                break
        # 仅当唯一返回行就是目标 symbol 时才回退（避免误用其它合约）
        if not info and symbols and len(symbols) == 1:
            only = symbols[0] if isinstance(symbols[0], dict) else {}
            if str(only.get("symbol") or "").upper() == sym:
                info = only
        row_cache[sym] = info
        return info

    def futures_contract_status(self, symbol: str) -> str:
        """合约状态：TRADING / PENDING_TRADING / MISSING / …"""
        info = self._fetch_futures_symbol_row(symbol)
        if not info:
            return "MISSING"
        status = str(info.get("status") or info.get("contractStatus") or "").upper()
        return status or "UNKNOWN"

    def ensure_futures_tradable(self, symbol: str, *, side: str = "") -> bool:
        """开仓前确认执行端可交易；Demo 常见 PENDING_TRADING / 缺失。"""
        status = self.futures_contract_status(symbol)
        if status == "TRADING":
            return True
        tag = f" {side}" if side else ""
        if status == "MISSING":
            logger.warning(
                "Skip futures open%s %s: not on execution venue exchangeInfo "
                "(Demo/实盘合约目录不同步)",
                tag,
                symbol,
            )
        else:
            logger.warning(
                "Skip futures open%s %s: contract status=%s (need TRADING; "
                "Demo 常滞后于实盘行情)",
                tag,
                symbol,
                status,
            )
        return False

    def _futures_lot_filters(self, symbol: str) -> dict[str, Any]:
        """LOT_SIZE / MARKET_LOT_SIZE / quantityPrecision。"""
        from decimal import Decimal

        sym = str(symbol).upper()
        cache = getattr(self, "_lot_filter_cache", None)
        if cache is None:
            self._lot_filter_cache = {}
            cache = self._lot_filter_cache
        if sym in cache:
            return cache[sym]

        info = self._fetch_futures_symbol_row(sym)

        step = Decimal("0.001")
        market_step: Decimal | None = None
        min_qty = Decimal("0")
        max_qty = Decimal("0")
        min_notional = Decimal("5")
        for f in info.get("filters") or []:
            ftype = str(f.get("filterType") or "")
            if ftype == "LOT_SIZE":
                step = Decimal(str(f.get("stepSize") or step))
                min_qty = Decimal(str(f.get("minQty") or 0))
            elif ftype == "MARKET_LOT_SIZE":
                raw = f.get("stepSize")
                if raw not in (None, "", "0", "0.0"):
                    market_step = Decimal(str(raw))
                mq = f.get("minQty")
                if mq not in (None, ""):
                    min_qty = max(min_qty, Decimal(str(mq)))
                xq = f.get("maxQty")
                if xq not in (None, ""):
                    max_qty = Decimal(str(xq))
            elif ftype in ("MIN_NOTIONAL", "NOTIONAL"):
                min_notional = Decimal(
                    str(f.get("notional") or f.get("minNotional") or min_notional)
                )

        try:
            qty_precision = int(info.get("quantityPrecision"))
        except (TypeError, ValueError):
            qty_precision = -1

        # 市价单优先用 MARKET_LOT_SIZE；再与 quantityPrecision 对齐（取更粗）
        eff = market_step if market_step is not None and market_step > 0 else step
        if qty_precision >= 0:
            prec_step = Decimal(1).scaleb(-qty_precision)
            if prec_step > eff:
                eff = prec_step

        out = {
            "step": eff,
            "lot_step": step,
            "market_step": market_step,
            "min_qty": min_qty,
            "max_qty": max_qty,
            "min_notional": min_notional,
            "quantity_precision": qty_precision,
            "status": str(info.get("status") or info.get("contractStatus") or "").upper()
            or ("MISSING" if not info else "UNKNOWN"),
        }
        cache[sym] = out
        return out

    @staticmethod
    def _floor_to_step(qty: float, step: float) -> float:
        from decimal import Decimal, ROUND_DOWN

        if step <= 0:
            return float(qty)
        q = Decimal(str(qty))
        s = Decimal(str(step))
        floored = (q / s).to_integral_value(rounding=ROUND_DOWN) * s
        return float(floored)

    @staticmethod
    def _fmt_qty(q: float, *, step: float | None = None, precision: int | None = None) -> str:
        """按 step / quantityPrecision 格式化，避免 float 尾巴触发 -1111。"""
        from decimal import Decimal, ROUND_DOWN

        d = Decimal(str(q))
        if step is not None and float(step) > 0:
            s = Decimal(str(step))
            d = (d / s).to_integral_value(rounding=ROUND_DOWN) * s
        if precision is not None and precision >= 0:
            quant = Decimal(1).scaleb(-int(precision))
            d = d.quantize(quant, rounding=ROUND_DOWN)
        text = format(d, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"

    def _market_qty(self, symbol: str, qty: float, *, price: float) -> float:
        """按合约 LOT/MARKET_LOT + quantityPrecision 向下取整。"""
        from decimal import Decimal

        filt = self._futures_lot_filters(symbol)
        step = float(filt["step"])
        min_qty = float(filt["min_qty"])
        min_notional = float(filt["min_notional"])
        qp = int(filt["quantity_precision"])
        q_str = self._fmt_qty(float(qty), step=step, precision=qp if qp >= 0 else None)
        q = float(q_str)
        if q < min_qty or q <= 0:
            raise ValueError(
                f"{symbol} futures qty below LOT_SIZE after floor "
                f"({qty} → {q_str}, step={filt['step']}, qp={qp})"
            )
        if price > 0 and Decimal(q_str) * Decimal(str(price)) < Decimal(str(min_notional)):
            raise ValueError(
                f"{symbol} futures notional {float(q_str) * price:.4f} "
                f"< minNotional {min_notional}"
            )
        return q

    def _order_qty_str(
        self,
        symbol: str,
        quantity: float,
        *,
        for_close: bool = False,
    ) -> str:
        """格式化下单数量；平仓时若向下取整为 0 则抬到 1 个 step（清尘仓）。"""
        filt = self._futures_lot_filters(symbol)
        step = float(filt["step"])
        qp = int(filt["quantity_precision"])
        qty = float(quantity)
        qty_str = self._fmt_qty(
            qty,
            step=step,
            precision=qp if qp >= 0 else None,
        )
        if float(qty_str) > 0:
            return qty_str
        if for_close and qty > 0 and step > 0:
            # 0.01 仓位被分批平仓成 0.005 → 取整为 0；改为按整步长一次清掉
            bumped = self._fmt_qty(
                max(qty, step),
                step=step,
                precision=qp if qp >= 0 else None,
            )
            if float(bumped) > 0:
                logger.info(
                    "Close qty floored to 0 for %s (raw=%s step=%s); bump to %s",
                    symbol,
                    qty,
                    step,
                    bumped,
                )
                return bumped
        raise ValueError(
            f"{symbol} order qty formats to 0 (raw={qty}, step={step}, qp={qp})"
        )

    def _market_max_qty(self, symbol: str) -> float:
        try:
            return float(self._futures_lot_filters(symbol).get("max_qty") or 0)
        except Exception:
            return 0.0

    def _close_chunks(self, symbol: str, quantity: float) -> list[float]:
        """市价单单笔不能超过 MARKET_LOT_SIZE.maxQty，超出部分拆成多笔。"""
        qty = float(quantity)
        step = 0.0
        try:
            step = float(self._futures_lot_filters(symbol).get("step") or 0)
        except Exception:
            step = 0.0
        max_qty = self._market_max_qty(symbol)
        if max_qty <= 0 or qty <= max_qty:
            return [qty]
        cap = self._floor_to_step(max_qty, step) if step > 0 else max_qty
        if cap <= 0:
            return [qty]
        chunks: list[float] = []
        left = qty
        while left > cap + 1e-12:
            chunks.append(cap)
            left -= cap
        if left > 1e-12:
            chunks.append(self._floor_to_step(left, step) if step > 0 else left)
        return [c for c in chunks if c > 0]

    def place_market_order(
        self,
        *,
        symbol: str,
        side: str,
        position_side: str,
        quantity: float,
        for_close: bool = False,
    ) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("Live USDT-M trading is disabled")
        if not self.client.api_key or not self.client.api_secret:
            raise RuntimeError("Missing Binance futures API credentials")
        filt = self._futures_lot_filters(symbol)
        qp = int(filt["quantity_precision"])
        qty_str = self._order_qty_str(symbol, float(quantity), for_close=for_close)
        params: dict[str, Any] = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": "MARKET",
            "quantity": qty_str,
            "positionSide": position_side.upper(),
            "newOrderRespType": "RESULT",
        }
        logger.info(
            "Demo futures MARKET %s %s %s qty=%s step=%s qp=%s",
            params["symbol"],
            params["side"],
            params["positionSide"],
            params["quantity"],
            filt["step"],
            qp,
        )
        return self.client.request("POST", "/fapi/v1/order", params, signed=True)

    def place_market_close(
        self,
        *,
        symbol: str,
        side: str,
        position_side: str,
        quantity: float,
        fallback_price: float,
    ) -> tuple[float, float, float, dict[str, Any]] | None:
        """市价平仓；超过单笔上限时拆单。返回 (均价, 成交量, 手续费, 最后一笔订单)。

        前面的拆单已成交、后面失败时，返回已成交部分，调用方按部分平仓记账。
        """
        chunks = self._close_chunks(symbol, quantity)
        if len(chunks) > 1:
            logger.info(
                "Close %s qty=%s exceeds market maxQty=%s; split into %s orders",
                symbol,
                quantity,
                self._market_max_qty(symbol),
                len(chunks),
            )
        filled_total = 0.0
        quote_total = 0.0
        fee_total = 0.0
        last: dict[str, Any] | None = None
        for chunk in chunks:
            try:
                order = self.place_market_order(
                    symbol=symbol,
                    side=side,
                    position_side=position_side,
                    quantity=chunk,
                    for_close=True,
                )
            except Exception as exc:
                logger.warning("Live futures CLOSE failed %s: %s", symbol, exc)
                break
            resolved = self._resolve_close_avg(
                order, fallback_price=float(fallback_price or 0), symbol=symbol
            )
            if resolved is None:
                break
            avg, filled, fee = resolved
            filled_total += filled
            quote_total += avg * filled
            fee_total += fee
            last = order
            if filled + 1e-9 < chunk:
                break
        if last is None or filled_total <= 0:
            return None
        return quote_total / filled_total, filled_total, fee_total, last

    def _bnb_usdt(self) -> float | None:
        try:
            data = self.client.request(
                "GET", "/fapi/v1/ticker/price", {"symbol": "BNBUSDT"}, signed=False
            )
            px = float(data.get("price") or 0)
            return px if px > 0 else None
        except Exception:
            return None

    def _fetch_user_trades(self, symbol: str, order_id: Any) -> list[dict[str, Any]]:
        data = self.client.request(
            "GET",
            "/fapi/v1/userTrades",
            {"symbol": str(symbol).upper(), "orderId": int(order_id)},
            signed=True,
        )
        return list(data or [])

    def _parse_order(self, order: dict[str, Any]) -> tuple[float, float, float]:
        """(avg_price, qty, fee_usdt)。手续费优先 /fapi/v1/userTrades 成交回报。"""
        parsed = parse_futures_order_with_trades(
            order,
            fetch_trades=self._fetch_user_trades,
            bnb_usdt=self._bnb_usdt(),
        )
        return parsed.avg_price, parsed.qty, parsed.fee_usdt

    def _query_order(self, symbol: str, order_id: Any) -> dict[str, Any] | None:
        try:
            data = self.client.request(
                "GET",
                "/fapi/v1/order",
                {"symbol": str(symbol).upper(), "orderId": int(order_id)},
                signed=True,
            )
        except Exception as exc:
            logger.info("Query futures order %s #%s failed: %s", symbol, order_id, exc)
            return None
        return data if isinstance(data, dict) else None

    def _resolve_open_fill(
        self,
        order: dict[str, Any],
        *,
        symbol: str,
        fallback_price: float,
    ) -> tuple[float, float, float]:
        """Demo 市价单常 FILLED 但 avgPrice 为空；补查订单/成交，再用信号价兜底。

        若把已成交单当成空成交直接返回，交易所仓会留下，本地却不记账，
        随后对账写入镜像仓，但内存仓位数仍为 0，最大持仓和巡检都会失效。
        """
        avg, filled, fee = self._parse_order(order)
        status = str(order.get("status") or "").upper()
        order_id = order.get("orderId")
        if (filled <= 0 or avg <= 0) and order_id is not None:
            queried = self._query_order(symbol, order_id)
            if queried:
                q_avg, q_filled, q_fee = self._parse_order(queried)
                if q_filled > filled:
                    filled = q_filled
                if q_avg > 0:
                    avg = q_avg
                if q_fee > 0:
                    fee = q_fee
                status = str(queried.get("status") or status).upper()
        if filled <= 0 and status == "FILLED":
            try:
                filled = float(order.get("executedQty") or 0)
            except (TypeError, ValueError):
                filled = 0.0
        if filled > 0 and avg <= 0:
            mark = float(fallback_price or 0)
            if mark <= 0:
                try:
                    data = self.client.request(
                        "GET",
                        "/fapi/v1/ticker/price",
                        {"symbol": str(symbol).upper()},
                        signed=False,
                    )
                    mark = float((data or {}).get("price") or 0)
                except Exception:
                    mark = 0.0
            if mark > 0:
                logger.warning(
                    "Live futures OPEN avgPrice missing %s; fallback price=%.8f qty=%s",
                    symbol,
                    mark,
                    filled,
                )
                avg = mark
        return avg, filled, fee

    def _resolve_close_avg(
        self,
        order: dict[str, Any],
        *,
        fallback_price: float,
        symbol: str,
    ) -> tuple[float, float, float] | None:
        """平仓成交价；Demo/部分回报 avgPrice=0 时回退 mark，禁止按 0 价记全亏。"""
        avg, filled, fee = self._parse_order(order)
        if filled <= 0:
            return None
        if avg > 0:
            return avg, filled, fee
        mark = float(fallback_price or 0)
        if mark <= 0:
            logger.warning(
                "Live futures CLOSE empty avgPrice and no mark %s order=%s",
                symbol,
                {k: order.get(k) for k in ("orderId", "status", "avgPrice", "executedQty", "cumQuote")},
            )
            return None
        logger.warning(
            "Live futures CLOSE avgPrice=0 %s; fallback mark=%.8f orderId=%s",
            symbol,
            mark,
            order.get("orderId"),
        )
        return mark, filled, fee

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
            logger.info("Skip futures open %s: live futures disabled", symbol)
            return None
        if self.db is None:
            raise RuntimeError("LiveFuturesExecutor requires db for position mirror")
        if price <= 0:
            return None
        # 内存仓可能落后于对账写入的本地镜像；开仓前以 DB 为准，避免超上限/重复加仓
        self.restore_from_db(conn)
        if self._find_open(symbol, side):
            logger.info("Skip futures open %s %s: already open", symbol, side)
            return None
        opening = getattr(self, "_opening", None)
        if opening is None:
            opening = set()
            self._opening = opening
        open_key = (str(symbol).upper(), str(side).upper())
        if open_key in opening:
            logger.warning("Skip futures open %s %s: open already in flight", symbol, side)
            return None
        opening.add(open_key)
        try:
            return self._open_position_locked(
                conn,
                symbol=symbol,
                side=side,
                price=price,
                margin_usdt=margin_usdt,
                leverage=leverage,
                signal_time=signal_time,
                alert_type=alert_type,
                alert_level=alert_level,
                score=score,
            )
        finally:
            opening.discard(open_key)

    def _open_position_locked(
        self,
        conn: Any,
        *,
        symbol: str,
        side: PositionSide,
        price: float,
        margin_usdt: float | None,
        leverage: int | None,
        signal_time: datetime | None,
        alert_type: str,
        alert_level: str,
        score: float,
    ) -> TradeRecord | None:
        exchange_pos = self._exchange_position(symbol, side)
        if exchange_pos is None:
            logger.warning(
                "Skip futures open %s %s: exchange position unknown", symbol, side
            )
            return None
        if float(exchange_pos.get("quantity") or 0) > 0:
            logger.warning(
                "Skip futures open %s %s: exchange already holds qty=%s",
                symbol,
                side,
                exchange_pos.get("quantity"),
            )
            self._adopt_exchange_position(
                conn, symbol=symbol, side=side, exchange_pos=exchange_pos
            )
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
        if qty <= 0:
            return None

        avail = self.get_wallet_balance()
        if avail < margin * 0.5:
            raise ValueError(f"insufficient futures wallet ({avail:.2f} < ~{margin:.2f})")

        # Demo 合约目录常滞后实盘：PENDING_TRADING / 缺失会变成 -1121，先跳过并打日志
        if not self.ensure_futures_tradable(symbol, side=side):
            return None

        self._ensure_hedge_mode()
        # marginType 失败（尤其 Demo 400）不得阻断下单
        try:
            self.set_margin_type(symbol)
        except Exception as exc:
            logger.info("set_margin_type %s soft-fail: %s", symbol, exc)
        try:
            self.set_leverage(symbol, lev)
        except Exception as exc:
            logger.warning("set_leverage %s failed (continue): %s", symbol, exc)
        try:
            qty = self._market_qty(symbol, qty, price=float(price))
        except Exception as exc:
            logger.warning("Live futures OPEN qty reject %s %s: %s", symbol, side, exc)
            return None
        try:
            if side == "LONG":
                order = self.place_market_order(
                    symbol=symbol, side="BUY", position_side="LONG", quantity=qty
                )
            else:
                order = self.place_market_order(
                    symbol=symbol, side="SELL", position_side="SHORT", quantity=qty
                )
        except Exception as exc:
            logger.warning("Live futures OPEN failed %s %s: %s", symbol, side, exc)
            return None

        avg, filled, fee = self._resolve_open_fill(
            order, symbol=symbol, fallback_price=float(price)
        )
        if filled <= 0 or avg <= 0:
            logger.warning(
                "Live futures OPEN empty fill %s %s order=%s",
                symbol,
                side,
                {k: order.get(k) for k in ("orderId", "status", "avgPrice", "executedQty")},
            )
            return None
        # 拒绝「开了尘仓」：成交名义远小于硬性最小仓位 / 目标
        intended_notional = notional
        filled_notional = float(filled) * float(avg)
        try:
            exch_min = float(self._futures_lot_filters(symbol).get("min_notional") or 5)
        except Exception:
            exch_min = 5.0
        hard_min = float(self.min_notional_usdt or 0)
        min_fill = max(exch_min, hard_min, intended_notional * 0.2)
        if filled_notional + 1e-9 < min_fill:
            logger.warning(
                "Live futures OPEN undersize fill %s %s filled_notional=%.4f "
                "< min_fill=%.4f (intended=%.2f); reversing dust",
                symbol,
                side,
                filled_notional,
                min_fill,
                intended_notional,
            )
            try:
                if side == "LONG":
                    self.place_market_order(
                        symbol=symbol,
                        side="SELL",
                        position_side="LONG",
                        quantity=filled,
                        for_close=True,
                    )
                else:
                    self.place_market_order(
                        symbol=symbol,
                        side="BUY",
                        position_side="SHORT",
                        quantity=filled,
                        for_close=True,
                    )
            except Exception as rev_exc:
                logger.warning(
                    "Reverse undersize open failed %s %s: %s", symbol, side, rev_exc
                )
            return None
        exch_oid = order.get("orderId")
        client_oid = order.get("clientOrderId")
        # 实际占用保证金 ≈ 名义 / 杠杆
        actual_margin = (filled * avg) / lev
        now = signal_time or datetime.now(timezone.utc)
        liq = estimate_liquidation_price(
            side=side, entry_price=avg, leverage=lev, mmr=self.mmr
        )
        # 成交已经发生。记账失败必须重试，不能让本地空仓后再被下一笔信号加仓。
        last_lock: Exception | None = None
        for attempt in range(5):
            try:
                return self._book_open_fill(
                    conn,
                    symbol=symbol,
                    side=side,
                    avg=avg,
                    filled=filled,
                    fee=fee,
                    lev=lev,
                    actual_margin=actual_margin,
                    now=now,
                    liq=liq,
                    exch_oid=exch_oid,
                    client_oid=client_oid,
                    alert_type=alert_type,
                    alert_level=alert_level,
                    score=score,
                )
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                last_lock = exc
                logger.warning(
                    "Live futures OPEN book locked %s %s attempt=%s: %s",
                    symbol,
                    side,
                    attempt + 1,
                    exc,
                )
                try:
                    conn.rollback()
                except Exception:
                    pass
                time.sleep(0.25 * (attempt + 1))
        logger.error(
            "Live futures OPEN filled but not booked %s %s order=%s: %s",
            symbol,
            side,
            exch_oid,
            last_lock,
        )
        raise sqlite3.OperationalError(
            f"filled open not booked {symbol} {side} order={exch_oid}"
        )

    def _book_open_fill(
        self,
        conn: Any,
        *,
        symbol: str,
        side: PositionSide,
        avg: float,
        filled: float,
        fee: float,
        lev: int,
        actual_margin: float,
        now: datetime,
        liq: float,
        exch_oid: Any,
        client_oid: Any,
        alert_type: str,
        alert_level: str,
        score: float,
    ) -> TradeRecord:
        pos_id = self.db.insert_position(
            conn,
            {
                "symbol": symbol,
                "market": self.market,
                "entry_price": avg,
                "entry_cost_usdt": actual_margin,
                "quantity": filled,
                "peak_price": avg,
                "entry_time": now.isoformat(),
                "run_id": self.run_id,
                "position_side": side,
                "leverage": lev,
                "margin_type": self.margin_type,
                "margin_usdt": actual_margin,
                "liquidation_price": liq,
                "funding_paid_usdt": 0.0,
                "trough_price": avg,
                "open_fee_usdt": fee,
                "exchange_order_id": exch_oid,
                "exchange": "binance"
            },
        )
        self._positions[pos_id] = {
            "id": pos_id,
            "symbol": symbol,
            "market": self.market,
            "entry_price": avg,
            "entry_cost_usdt": actual_margin,
            "quantity": filled,
            "peak_price": avg,
            "trough_price": avg,
            "entry_time": now.isoformat(),
            "status": "open",
            "position_side": side,
            "leverage": lev,
            "margin_type": self.margin_type,
            "margin_usdt": actual_margin,
            "liquidation_price": liq,
            "funding_paid_usdt": 0.0,
            "open_fee_usdt": fee,
            "run_id": self.run_id,
            "exchange_order_id": exch_oid,
        }
        trade_side = "open_long" if side == "LONG" else "open_short"
        order_no = make_order_no(trade_side, symbol, now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": self.mode,
                "symbol": symbol,
                "market": self.market,
                "side": trade_side,
                "price": avg,
                "quantity": filled,
                "cost_usdt": actual_margin,
                "fee_usdt": fee,
                "alert_type": alert_type,
                "alert_level": alert_level,
                "score": score,
                "score_breakdown": {
                    "leverage": lev,
                    "notional": filled * avg,
                    "position_side": side,
                    "exchange": True,
                },
                "signal_time": now.isoformat(),
                "position_id": pos_id,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange_order_id": exch_oid,
                "client_order_id": client_oid,
                "exchange": "binance",
            },
        )
        return TradeRecord(
            id=trade_id,
            symbol=symbol,
            side=trade_side,
            price=avg,
            quantity=filled,
            cost_usdt=actual_margin,
            balance_after=0.0,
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
        if not self.enabled or self.db is None:
            return None
        pos = self._positions.get(position_id)
        if not pos or pos.get("status") != "open":
            row = self.db.get_position_by_id(conn, position_id)
            if not row or row["status"] != "open" or row["market"] != self.market:
                return None
            pos = dict(row)
            self._positions[position_id] = pos

        side = str(pos.get("position_side") or "LONG").upper()
        if side not in ("LONG", "SHORT"):
            side = "LONG"
        pct_clamped = max(1.0, min(100.0, float(pct)))
        ratio = pct_clamped / 100.0
        total_qty = float(pos["quantity"])
        total_margin = float(pos.get("margin_usdt") or pos["entry_cost_usdt"])
        sell_qty = total_qty * ratio
        if sell_qty <= 0:
            return None
        # 尘仓 / 分批后不足 1 step：改为全平，避免 qty 取整成 0 反复失败
        try:
            filt = self._futures_lot_filters(str(pos["symbol"]))
            step = float(filt["step"])
            min_n = float(filt.get("min_notional") or 5)
        except Exception:
            step, min_n = 0.0, 5.0
        mark_px = float(price or pos.get("entry_price") or 0)
        notional = abs(total_qty * mark_px) if mark_px > 0 else 0.0
        floored = self._floor_to_step(sell_qty, step) if step > 0 else sell_qty
        if floored <= 0 and total_qty > 0:
            sell_qty = total_qty
            pct_clamped = 100.0
        elif notional > 0 and notional < min_n and pct_clamped < 99.9:
            sell_qty = total_qty
            pct_clamped = 100.0

        closed = self.place_market_close(
            symbol=str(pos["symbol"]),
            side="SELL" if side == "LONG" else "BUY",
            position_side=side,
            quantity=sell_qty,
            fallback_price=float(price or 0),
        )
        if closed is None:
            return None
        avg, filled, fee, order = closed
        exch_oid = order.get("orderId")
        client_oid = order.get("clientOrderId")
        # 用成交价算实现盈亏（交易所已扣费；fee 能拿到则并入）
        entry = float(pos["entry_price"])
        if side == "LONG":
            gross = (avg - entry) * filled
        else:
            gross = (entry - avg) * filled
        open_fee = float(pos.get("open_fee_usdt") or 0.0) * (filled / total_qty)
        pnl_usdt = gross - fee - open_fee
        sell_margin = total_margin * (filled / total_qty)
        pnl_pct = (pnl_usdt / sell_margin * 100) if sell_margin else 0.0
        now = signal_time or datetime.now(timezone.utc)

        # 拆单只成交一部分时按实际成交量记账，剩余仓位继续巡检
        full_close = pct_clamped >= 99.99 and filled + 1e-9 >= sell_qty
        if full_close:
            pos["status"] = "closed"
            self.db.close_position(conn, position_id, now)
        else:
            remain_qty = max(0.0, total_qty - filled)
            remain_margin = max(0.0, total_margin - sell_margin)
            pos["quantity"] = remain_qty
            pos["margin_usdt"] = remain_margin
            pos["entry_cost_usdt"] = remain_margin
            pos["open_fee_usdt"] = float(pos.get("open_fee_usdt") or 0) - open_fee
            self.db.update_position_size(
                conn,
                position_id,
                quantity=remain_qty,
                entry_cost_usdt=remain_margin,
            )
            self.db.update_position_futures_fields(
                conn,
                position_id,
                margin_usdt=remain_margin,
                open_fee_usdt=pos["open_fee_usdt"],
            )

        trade_side = "close_long" if side == "LONG" else "close_short"
        order_no = make_order_no(trade_side, pos["symbol"], now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": self.mode,
                "symbol": pos["symbol"],
                "market": self.market,
                "side": trade_side,
                "price": avg,
                "quantity": filled,
                "cost_usdt": sell_margin,
                "fee_usdt": fee,
                "alert_type": alert_type,
                "alert_level": "A",
                "score": 0.0,
                "score_breakdown": {"exchange": True, "close_pct": pct_clamped},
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
        return TradeRecord(
            id=trade_id,
            symbol=pos["symbol"],
            side=trade_side,
            price=avg,
            quantity=filled,
            cost_usdt=sell_margin,
            balance_after=self.get_wallet_balance(),
            position_id=position_id,
            pnl_usdt=pnl_usdt,
            pnl_pct=pnl_pct,
            order_no=order_no,
            fee_usdt=fee,
        )

    def close_exchange_position(
        self,
        conn: Any,
        *,
        symbol: str,
        side: str,
        price: float,
        pct: float = 100.0,
        signal_time: datetime | None = None,
        alert_type: str = "EXCHANGE_CLOSE",
    ) -> TradeRecord | None:
        """按交易所仓位市价平仓（可无本地镜像）。"""
        if not self.enabled or self.db is None:
            return None
        symbol = str(symbol).upper()
        side_u = str(side or "LONG").upper()
        if side_u not in ("LONG", "SHORT"):
            side_u = "LONG"
        pct_clamped = max(1.0, min(100.0, float(pct)))
        try:
            rows = self.client.request(
                "GET", "/fapi/v2/positionRisk", {"symbol": symbol}, signed=True
            )
        except Exception as exc:
            logger.warning("positionRisk for close %s failed: %s", symbol, exc)
            return None
        qty = 0.0
        entry = float(price or 0)
        for row in rows if isinstance(rows, list) else []:
            amt = float(row.get("positionAmt") or 0)
            pos_side = str(row.get("positionSide") or "BOTH").upper()
            if pos_side == "BOTH":
                if side_u == "LONG" and amt > 0:
                    qty = abs(amt)
                    entry = float(row.get("entryPrice") or entry)
                    break
                if side_u == "SHORT" and amt < 0:
                    qty = abs(amt)
                    entry = float(row.get("entryPrice") or entry)
                    break
            elif pos_side == side_u and abs(amt) > 0:
                qty = abs(amt)
                entry = float(row.get("entryPrice") or entry)
                break
        sell_qty = qty * (pct_clamped / 100.0)
        if sell_qty <= 0:
            return None
        try:
            filt = self._futures_lot_filters(symbol)
            step = float(filt["step"])
            min_n = float(filt.get("min_notional") or 5)
        except Exception:
            step, min_n = 0.0, 5.0
        mark_px = float(price or entry or 0)
        notional = abs(qty * mark_px) if mark_px > 0 else 0.0
        floored = self._floor_to_step(sell_qty, step) if step > 0 else sell_qty
        if (floored <= 0 and qty > 0) or (notional > 0 and notional < min_n):
            sell_qty = qty
            pct_clamped = 100.0
        closed = self.place_market_close(
            symbol=symbol,
            side="SELL" if side_u == "LONG" else "BUY",
            position_side=side_u,
            quantity=sell_qty,
            fallback_price=float(price or entry or 0),
        )
        if closed is None:
            return None
        avg, filled, fee, order = closed
        if side_u == "LONG":
            gross = (avg - entry) * filled
        else:
            gross = (entry - avg) * filled
        pnl_usdt = gross - fee
        margin = (filled * entry) / max(1, int(self.default_leverage))
        pnl_pct = (pnl_usdt / margin * 100) if margin else 0.0
        now = signal_time or datetime.now(timezone.utc)
        trade_side = "close_long" if side_u == "LONG" else "close_short"
        order_no = make_order_no(trade_side, symbol, now)
        trade_id = self.db.insert_trade(
            conn,
            {
                "mode": self.mode,
                "symbol": symbol,
                "market": self.market,
                "side": trade_side,
                "price": avg,
                "quantity": filled,
                "cost_usdt": margin,
                "fee_usdt": fee,
                "alert_type": alert_type,
                "alert_level": "A",
                "score": 0.0,
                "score_breakdown": {"exchange_only": True, "close_pct": pct_clamped},
                "signal_time": now.isoformat(),
                "position_id": None,
                "pnl_usdt": pnl_usdt,
                "pnl_pct": pnl_pct,
                "run_id": self.run_id,
                "order_no": order_no,
                "exchange_order_id": order.get("orderId"),
                "client_order_id": order.get("clientOrderId"),
                "exchange": "binance"
            },
        )
        return TradeRecord(
            id=trade_id,
            symbol=symbol,
            side=trade_side,
            price=avg,
            quantity=filled,
            cost_usdt=margin,
            balance_after=self.get_wallet_balance(),
            pnl_usdt=pnl_usdt,
            pnl_pct=pnl_pct,
            order_no=order_no,
            fee_usdt=fee,
        )

    def sweep_dust_positions(
        self,
        conn: Any,
        *,
        signal_time: datetime | None = None,
    ) -> list[TradeRecord]:
        """平掉名义低于交易所 MIN_NOTIONAL 的尘仓（如 OG 0.01 张），并释放仓位槽。"""
        if not self.enabled:
            return []
        now = signal_time or datetime.now(timezone.utc)
        records: list[TradeRecord] = []
        try:
            rows = self.client.request("GET", "/fapi/v2/positionRisk", signed=True)
        except Exception as exc:
            logger.warning("sweep_dust positionRisk failed: %s", exc)
            return []
        for row in rows if isinstance(rows, list) else []:
            amt = float(row.get("positionAmt") or 0)
            if abs(amt) <= 0:
                continue
            symbol = str(row.get("symbol") or "").upper()
            mark = float(row.get("markPrice") or row.get("entryPrice") or 0)
            if not symbol or mark <= 0:
                continue
            notional = abs(amt) * mark
            try:
                min_n = float(self._futures_lot_filters(symbol).get("min_notional") or 5)
            except Exception:
                min_n = 5.0
            if notional + 1e-9 >= min_n:
                continue
            pos_side = str(row.get("positionSide") or "BOTH").upper()
            if pos_side == "BOTH":
                side = "LONG" if amt > 0 else "SHORT"
            else:
                side = pos_side
            logger.info(
                "Sweep dust futures %s %s amt=%s notional=%.4f < minNotional=%g",
                side,
                symbol,
                amt,
                notional,
                min_n,
            )
            rec = self.close_exchange_position(
                conn,
                symbol=symbol,
                side=side,
                price=mark,
                pct=100.0,
                signal_time=now,
                alert_type="DUST_SWEEP",
            )
            if rec:
                records.append(rec)
                # 同步关掉本地镜像
                local = self._find_open(symbol, side)  # type: ignore[arg-type]
                if local and local.get("id") is not None:
                    try:
                        self.db.close_position(conn, int(local["id"]), now)
                        self._positions.pop(int(local["id"]), None)
                    except Exception:
                        pass
        return records

    def close_all(
        self,
        conn: Any,
        prices: dict[str, float],
        *,
        signal_time: datetime | None = None,
    ) -> list[TradeRecord]:
        records: list[TradeRecord] = []
        now = signal_time or datetime.now(timezone.utc)
        closed_keys: set[str] = set()
        for pos in list(self.get_open_positions()):
            sym = pos["symbol"]
            px = prices.get(sym) or float(pos["entry_price"])
            pid = int(pos["id"])
            side = str(pos.get("position_side") or "LONG").upper()
            # 拆单中途失败时仓位仍开着，立刻再平剩余数量
            for _attempt in range(4):
                current = self._positions.get(pid)
                if current is None or current.get("status") != "open":
                    break
                rec = self.close_position(
                    conn,
                    pid,
                    price=float(px),
                    pct=100.0,
                    signal_time=now,
                    alert_type="CLOSE_ALL",
                )
                if not rec:
                    break
                records.append(rec)
            current = self._positions.get(pid)
            if current is None or current.get("status") != "open":
                closed_keys.add(f"{sym}:{side}")

        # 补平交易所仍有、本地已无镜像的合约仓
        try:
            rows = self.client.request("GET", "/fapi/v2/positionRisk", signed=True)
        except Exception as exc:
            logger.warning("close_all positionRisk failed: %s", exc)
            rows = []
        for row in rows if isinstance(rows, list) else []:
            amt = float(row.get("positionAmt") or 0)
            if abs(amt) <= 0:
                continue
            symbol = str(row.get("symbol") or "").upper()
            pos_side = str(row.get("positionSide") or "BOTH").upper()
            if pos_side == "BOTH":
                side = "LONG" if amt > 0 else "SHORT"
            else:
                side = pos_side
            key = f"{symbol}:{side}"
            if key in closed_keys:
                continue
            px = prices.get(symbol) or float(row.get("markPrice") or row.get("entryPrice") or 0)
            if px <= 0:
                continue
            rec = self.close_exchange_position(
                conn,
                symbol=symbol,
                side=side,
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
        if self.db is None:
            return
        pos = self._positions.get(position_id)
        if not pos or pos.get("status") != "open":
            return
        mark = float(mark_price)
        peak = float(pos.get("peak_price") or pos["entry_price"])
        trough = float(pos.get("trough_price") or pos["entry_price"])
        if mark > peak:
            pos["peak_price"] = mark
            self.db.update_position_peak(conn, position_id, mark)
        if mark < trough:
            pos["trough_price"] = mark
            self.db.update_position_trough(conn, position_id, mark)

    def settle_funding(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """交易所自行结算资金费；本地不再扣减。"""
        return []

    # 兼容旧骨架调用
    def open_long(self, symbol: str, quantity: float, leverage: int | None = None) -> dict[str, Any]:
        self._ensure_hedge_mode()
        self.set_margin_type(symbol)
        self.set_leverage(symbol, leverage)
        return self.place_market_order(
            symbol=symbol, side="BUY", position_side="LONG", quantity=quantity
        )

    def open_short(self, symbol: str, quantity: float, leverage: int | None = None) -> dict[str, Any]:
        self._ensure_hedge_mode()
        self.set_margin_type(symbol)
        self.set_leverage(symbol, leverage)
        return self.place_market_order(
            symbol=symbol, side="SELL", position_side="SHORT", quantity=quantity
        )

    def close_long(self, symbol: str, quantity: float) -> dict[str, Any]:
        return self.place_market_order(
            symbol=symbol, side="SELL", position_side="LONG", quantity=quantity
        )

    def close_short(self, symbol: str, quantity: float) -> dict[str, Any]:
        return self.place_market_order(
            symbol=symbol, side="BUY", position_side="SHORT", quantity=quantity
        )
