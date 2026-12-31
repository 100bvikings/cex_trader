from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from api.serializers import alert_signal_to_dict
from core.alert_intervals import interval_minutes_for, sell_patrol_kline_intervals
from core.futures_patrol import evaluate_futures_positions
from core.models import AlertSignal, Market
from core.position_patrol import PatrolHit, evaluate_open_positions
from core.pump_detector import compute_pump_metrics
from core.strategy_log import log_strategy_event
from core.venue_futures_patrol import evaluate_venue_futures_hard_stops
from exchanges import MarketKind as XMarketKind
from exchanges.venue_exec import (
    list_venue_futures_positions,
    place_venue_futures_market_close,
    record_venue_futures_trade,
)
from notifier.telegram import notify_signal
from trading.funding import parse_premium_index, should_settle_slot
from trading.models import TradeSignal
from trading.mode_util import is_binance_demo, trading_mode

if TYPE_CHECKING:
    from live.ports import MonitorHost

logger = logging.getLogger("monitor.patrol")


class PatrolService:
    """持仓巡检与资金费结算循环。"""

    def __init__(self, host: "MonitorHost") -> None:
        self._h = host

    async def emit_sell_alert(self, hit: PatrolHit) -> None:
        """卖出告警 → 记录 / 推送 / 模拟盘平仓（与买入告警触发买入对称）。"""
        sell = hit.sell
        pos = hit.position
        iv_min = interval_minutes_for(hit.kline_interval)
        metrics = compute_pump_metrics(
            hit.candles, Market.SPOT, self._h.config.get("pump", {}), iv_min
        )
        signal = AlertSignal(
            symbol=sell.symbol,
            market=sell.market,
            alert_type=sell.alert_type,
            level=sell.level,
            score=sell.score,
            price=sell.price,
            metrics=metrics,
            signal_time=sell.signal_time,
            message=sell.reason,
            signal_source="binance_market",
        )
        if not self._h.alert_manager.should_emit(signal):
            return

        self._h.state.stats["alerts"] += 1
        bal = self._h.paper.get_balance()
        notify_signal(signal, self._h.config, bal)
        alert_payload = {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
        self._h.notify.push_dashboard_event(alert_payload)

        ts = TradeSignal(
            symbol=sell.symbol,
            market="spot",
            side="sell",
            price=sell.price,
            alert_type=sell.alert_type,
            alert_level=sell.level,
            score=sell.score,
            signal_time=sell.signal_time,
            reason=sell.reason,
        )
        close_pct = float(getattr(sell, "close_pct", 100) or 100)
        with self._h.db.session() as conn:
            alert_id = self._h.alert_manager.log_alert(conn, signal, run_id="live")
            if close_pct < 99.9 and hasattr(self._h.paper, "manual_close"):
                rec = self._h.paper.manual_close(
                    conn,
                    int(pos["id"]),
                    price=sell.price,
                    pct=close_pct,
                    signal_time=sell.signal_time,
                )
            else:
                rec = self._h.paper.on_sell_signal(ts, pos["id"], conn)
            if rec:
                # 记录分批档位，避免重复触发
                key = getattr(sell, "level_key", None)
                if key:
                    taken = set(pos.get("_partial_taken") or [])
                    taken.add(str(key))
                    pos["_partial_taken"] = list(taken)
                    self._h.db.set_runtime_state(
                        conn, f"partial_tp:{pos['id']}", list(taken)
                    )
                if alert_id:
                    self._h.db.link_alert_trade(conn, alert_id, rec.order_no)
                logger.info(
                    "Paper SELL %s @ %s pnl=%+.1f%% [%s] (%s)",
                    sell.symbol,
                    sell.price,
                    rec.pnl_pct or 0,
                    rec.order_no,
                    sell.alert_type,
                )
                self._h.notify.notify_trade(
                    action="close",
                    symbol=sell.symbol,
                    market="spot",
                    side="SELL",
                    price=sell.price,
                    rec=rec,
                    alert_type=sell.alert_type,
                    reason=sell.reason,
                )
                self._h.notify.push_dashboard_event(
                        {
                            "type": "trade",
                            "data": {
                                "side": "sell",
                                "symbol": sell.symbol,
                                "price": sell.price,
                                "pnl_pct": rec.pnl_pct,
                                "balance": rec.balance_after,
                                "order_no": rec.order_no,
                            },
                        }
                    )

    async def run_position_patrol(self) -> None:
        positions = (
            self._h.paper.get_open_positions()
            if getattr(self._h.paper, "enabled", False)
            else []
        )
        if positions:
            patrol_intervals = sell_patrol_kline_intervals(self._h.config)
            with self._h.db.session() as conn:
                for pos in positions:
                    saved = self._h.db.get_runtime_state(conn, f"partial_tp:{pos['id']}")
                    if isinstance(saved, list):
                        pos["_partial_taken"] = saved
                    meta = self._h.db.get_runtime_state(conn, f"pos_meta:{pos['id']}")
                    if isinstance(meta, dict):
                        pos["_pos_meta"] = meta
            hits = evaluate_open_positions(
                positions=list(positions),
                rest=self._h.rest,
                sell_detector=self._h.sell_detector,
                paper=self._h.paper,
                db=self._h.db,
                patrol_kline_interval=patrol_intervals[0],
                patrol_kline_intervals=patrol_intervals,
            )
            for hit in hits:
                await self.emit_sell_alert(hit)
        # 现货 / 多所已停用：不再巡检 OKX·Bitget 现货
        await self.run_futures_patrol()
        # 仅当仍配置了非币安 traders 时才跑 venue futures patrol（默认已关闭）
        if self._h.exchange_traders:
            await self.run_venue_futures_patrol()

    async def run_venue_spot_patrol(self) -> None:
        """已停用：系统仅做币安合约。"""
        return

    async def run_futures_patrol(self) -> None:
        positions = self._h.futures_paper.get_open_positions()
        risk = self._h.config.get("scoring", {}).get("sell_risk", {})
        fut_risk = {
            **risk,
            **(self._h.config.get("trading", {}).get("futures_paper", {}).get("risk") or {}),
        }
        with self._h.db.session() as conn:
            # 对账可能只写了 DB；巡检前把内存仓同步回来，否则止损/最长持仓不会触发
            restore = getattr(self._h.futures_paper, "restore_from_db", None)
            if callable(restore):
                restore(conn)
            # 先清交易所尘仓（名义 < MIN_NOTIONAL），避免占槽且平仓 qty=0 刷屏
            sweeper = getattr(self._h.futures_paper, "sweep_dust_positions", None)
            if callable(sweeper):
                try:
                    dust_recs = sweeper(conn)
                    for rec in dust_recs or []:
                        logger.info(
                            "Dust FUT CLOSE %s qty=%s [%s]",
                            rec.symbol,
                            rec.quantity,
                            rec.order_no,
                        )
                        try:
                            self._h.notify.notify_trade(
                                action="close",
                                symbol=rec.symbol,
                                market="usdt_m",
                                side="LONG" if "long" in str(rec.side) else "SHORT",
                                price=float(rec.price or 0),
                                rec=rec,
                                alert_type="DUST_SWEEP",
                                reason="名义低于交易所最小名义，清尘仓",
                            )
                        except Exception:
                            pass
                except Exception as exc:
                    logger.debug("sweep_dust_positions skipped: %s", exc)
            positions = self._h.futures_paper.get_open_positions()
            if not positions:
                return
            # 先刷新极值
            marks = self._h.rest.get_futures_prices(sorted({p["symbol"] for p in positions}))
            for pos in positions:
                px = marks.get(pos["symbol"])
                if px:
                    self._h.futures_paper.update_extremes(conn, int(pos["id"]), mark_price=px)
            # 恢复分批档位 / 快进快出持仓元数据
            opens = list(self._h.futures_paper.get_open_positions())
            for pos in opens:
                saved = self._h.db.get_runtime_state(conn, f"partial_tp:{pos['id']}")
                if isinstance(saved, list):
                    pos["_partial_taken"] = saved
                meta = self._h.db.get_runtime_state(conn, f"pos_meta:{pos['id']}")
                if isinstance(meta, dict):
                    pos["_pos_meta"] = meta
            hits = evaluate_futures_positions(
                positions=opens,
                rest=self._h.rest,
                risk=fut_risk,
                db=self._h.db,
                config=self._h.config,
            )
            # 巡逻可能用 K 线 high/low 抬高 peak/压低 trough，落库防漏锁利
            for pos in opens:
                tip_peak = float(pos.get("peak_price") or 0)
                tip_trough = float(pos.get("trough_price") or 0)
                mark = float(marks.get(pos["symbol"]) or 0)
                side = str(pos.get("position_side") or "LONG").upper()
                tip = tip_peak if side != "SHORT" else (tip_trough or mark)
                if tip > 0:
                    self._h.futures_paper.update_extremes(
                        conn, int(pos["id"]), mark_price=tip
                    )
                if tip_peak > 0 and tip_peak != tip:
                    self._h.futures_paper.update_extremes(
                        conn, int(pos["id"]), mark_price=tip_peak
                    )
                if tip_trough > 0 and tip_trough != tip:
                    self._h.futures_paper.update_extremes(
                        conn, int(pos["id"]), mark_price=tip_trough
                    )
            hit_ids = {int(h.position["id"]) for h in hits if h.position.get("id") is not None}
            for hit in hits:
                pos = hit.position
                close_pct = float(getattr(hit.sell, "close_pct", 100) or 100)
                details = {}
                if getattr(hit.sell, "score", None) is not None:
                    details = dict(getattr(hit.sell.score, "details", None) or {})
                rec = self._h.futures_paper.close_position(
                    conn,
                    int(pos["id"]),
                    price=hit.mark_price,
                    pct=close_pct,
                    alert_type=hit.sell.alert_type,
                )
                if not rec:
                    logger.warning(
                        "Futures patrol close failed %s %s qty=%s [%s]",
                        pos.get("position_side"),
                        pos.get("symbol"),
                        pos.get("quantity"),
                        hit.sell.alert_type,
                    )
                if rec:
                    key = getattr(hit.sell, "level_key", None)
                    if key and close_pct < 99.9:
                        taken = set(pos.get("_partial_taken") or [])
                        taken.add(str(key))
                        pos["_partial_taken"] = list(taken)
                        self._h.db.set_runtime_state(
                            conn, f"partial_tp:{pos['id']}", list(taken)
                        )
                    logger.info(
                        "Paper FUT CLOSE %s %s @ %s pnl=%+.1f%% pct=%.0f [%s] (%s)",
                        pos.get("position_side"),
                        pos["symbol"],
                        hit.mark_price,
                        rec.pnl_pct or 0,
                        close_pct,
                        rec.order_no,
                        hit.sell.alert_type,
                    )
                    log_strategy_event(
                        self._h.db,
                        conn,
                        event_type="patrol_exit",
                        symbol=pos["symbol"],
                        side=str(pos.get("position_side") or "LONG"),
                        alert_type=hit.sell.alert_type,
                        position_id=int(pos["id"]),
                        price=float(hit.mark_price),
                        pnl_pct=float(details.get("pnl_pct") or rec.pnl_pct or 0),
                        peak_pnl_pct=(
                            float(details["peak_pnl_pct"])
                            if details.get("peak_pnl_pct") is not None
                            else None
                        ),
                        close_pct=close_pct,
                        level_key=key,
                        reason=getattr(hit.sell, "reason", "") or "",
                        details={
                            **details,
                            "realized_pnl_usdt": rec.pnl_usdt,
                            "order_no": rec.order_no,
                            "quantity": rec.quantity,
                        },
                        run_id=getattr(self._h.futures_paper, "run_id", None),
                    )
                    self._h.notify.notify_trade(
                        action="close",
                        symbol=pos["symbol"],
                        market="usdt_m",
                        side=str(pos.get("position_side") or "LONG"),
                        price=hit.mark_price,
                        rec=rec,
                        alert_type=hit.sell.alert_type,
                        reason=getattr(hit.sell, "reason", "") or "",
                    )
            # 有浮盈却未动作：低频记 patrol_hold，便于查「漏锁利」
            for pos in opens:
                pid = int(pos["id"])
                if pid in hit_ids:
                    continue
                entry = float(pos.get("entry_price") or 0)
                peak = float(pos.get("peak_price") or entry)
                if entry <= 0:
                    continue
                side = str(pos.get("position_side") or "LONG").upper()
                if side == "SHORT":
                    trough = float(pos.get("trough_price") or entry)
                    peak_pnl = (entry - trough) / entry * 100
                else:
                    peak_pnl = (peak - entry) / entry * 100
                taken = set(pos.get("_partial_taken") or [])
                if peak_pnl < 2.0:
                    continue
                # 已触发过第一档则不必反复记 hold
                if "ladder:0" in taken and "spike" in taken:
                    continue
                cooldown_key = f"patrol_hold_log:{pid}"
                prev = self._h.db.get_runtime_state(conn, cooldown_key)
                now_iso = datetime.now(timezone.utc).isoformat()
                if isinstance(prev, dict) and prev.get("at"):
                    try:
                        last = datetime.fromisoformat(str(prev["at"]).replace("Z", "+00:00"))
                        if last.tzinfo is None:
                            last = last.replace(tzinfo=timezone.utc)
                        if (datetime.now(timezone.utc) - last).total_seconds() < 1800:
                            continue
                    except (TypeError, ValueError):
                        pass
                mark = float(marks.get(pos["symbol"]) or 0)
                mark_pnl = 0.0
                if mark > 0 and entry > 0:
                    mark_pnl = (
                        (entry - mark) / entry * 100
                        if side == "SHORT"
                        else (mark - entry) / entry * 100
                    )
                log_strategy_event(
                    self._h.db,
                    conn,
                    event_type="patrol_hold",
                    symbol=pos["symbol"],
                    side=side,
                    position_id=pid,
                    price=mark or None,
                    pnl_pct=round(mark_pnl, 2),
                    peak_pnl_pct=round(peak_pnl, 2),
                    reason="peak_green_no_exit",
                    details={
                        "partial_taken": sorted(taken),
                        "entry_price": entry,
                        "peak_price": peak,
                        "mark_price": mark,
                    },
                    run_id=getattr(self._h.futures_paper, "run_id", None),
                )
                self._h.db.set_runtime_state(
                    conn, cooldown_key, {"at": now_iso, "peak_pnl_pct": round(peak_pnl, 2)}
                )

    async def run_venue_futures_patrol(self) -> None:
        """OKX/Bitget 所内合约硬止损（不在本地 positions，币安合约巡检覆盖不到）。"""
        from exchanges.types import ExchangeId

        venues = [
            v
            for v in ("okx", "bitget")
            if ExchangeId(v) in self._h.exchange_traders
            and hasattr(self._h.exchange_traders[ExchangeId(v)], "place_futures_market_close")
            and hasattr(self._h.exchange_traders[ExchangeId(v)], "list_futures_positions")
        ]
        if not venues:
            return

        now = datetime.now(timezone.utc)
        for venue in venues:
            try:
                with self._h.db.session() as conn:
                    fired = self._h.db.get_runtime_state(conn, f"venue_fut_sl_cooldown:{venue}")
                    if not isinstance(fired, dict):
                        fired = {}
                positions = list_venue_futures_positions(
                    self._h.exchange_traders, venue=venue
                )
                # 缺 mark 时用行情补
                for pos in positions:
                    if float(pos.get("mark_price") or 0) > 0:
                        continue
                    base = str(pos.get("base") or "")
                    if not base:
                        continue
                    try:
                        client = self._h.exchange_traders[ExchangeId(venue)]
                        q = client.market.get_quote(XMarketKind.USDT_M, base)
                        if q and float(q.last or 0) > 0:
                            pos["mark_price"] = float(q.last)
                    except Exception:
                        pass
                hits = evaluate_venue_futures_hard_stops(
                    venue=venue,
                    positions=positions,
                    config=self._h.config,
                    signal_time=now,
                )
                for hit in hits:
                    symbol = hit.sell.symbol
                    side = str(hit.position.get("position_side") or "LONG").upper()
                    cool_key = f"{symbol}:{side}"
                    last_ts = str(fired.get(cool_key) or "")
                    if last_ts:
                        try:
                            last = datetime.fromisoformat(last_ts)
                            if last.tzinfo is None:
                                last = last.replace(tzinfo=timezone.utc)
                            if (now - last).total_seconds() < 900:
                                continue
                        except ValueError:
                            pass
                    base = str(hit.position.get("base") or symbol[:-4])
                    close_sz = float(
                        hit.position.get("close_size") or hit.position.get("quantity") or 0
                    )
                    if close_sz <= 0:
                        continue
                    try:
                        order = place_venue_futures_market_close(
                            self._h.exchange_traders,
                            venue=venue,
                            base=base,
                            side=side,
                            size=close_sz,
                            mgn_mode=str(hit.position.get("mgn_mode") or "isolated"),
                        )
                    except Exception as exc:
                        logger.warning(
                            "Venue FUT SL close failed %s %s on %s pnl=%.2f%%: %s",
                            side,
                            symbol,
                            venue,
                            hit.pnl_pct,
                            exc,
                        )
                        continue
                    fill = (order or {}).get("fill") if isinstance(order, dict) else None
                    logger.info(
                        "Venue FUT SL CLOSE %s %s on %s pnl=%.2f%% fill=%s",
                        side,
                        symbol,
                        venue,
                        hit.pnl_pct,
                        fill,
                    )
                    fired[cool_key] = now.isoformat()
                    with self._h.db.session() as conn:
                        self._h.db.set_runtime_state(
                            conn, f"venue_fut_sl_cooldown:{venue}", fired
                        )
                        try:
                            px = float(
                                (fill or {}).get("price")
                                or hit.sell.price
                                or hit.position.get("mark_price")
                                or 0
                            )
                            fqty = float(
                                (fill or {}).get("quantity")
                                or hit.position.get("quantity")
                                or 0
                            )
                            cost = float((fill or {}).get("cost_usdt") or px * fqty)
                            if px > 0 and fqty > 0 and cost > 0:
                                record_venue_futures_trade(
                                    self._h.db,
                                    conn,
                                    venue=venue,
                                    symbol=symbol,
                                    side=side,
                                    price=px,
                                    cost_usdt=cost,
                                    quantity=fqty,
                                    signal_time=now,
                                    alert_type=str(hit.sell.alert_type),
                                    alert_level="A",
                                    score=0.0,
                                    score_breakdown={
                                        "venue_fut_stop": True,
                                        "pnl_pct": hit.pnl_pct,
                                        "reason": hit.sell.reason,
                                    },
                                    exchange_order_id=str((fill or {}).get("order_id") or "")
                                    or None,
                                    action="close",
                                )
                        except Exception as exc:
                            logger.info("venue FUT SL trade log skipped: %s", exc)
                    try:
                        self._h.notify.notify_trade(
                            action="close",
                            symbol=symbol,
                            market="usdt_m",
                            side=side,
                            price=float(hit.sell.price or 0),
                            rec=None,
                            alert_type=str(hit.sell.alert_type),
                            reason=f"{venue} {hit.sell.reason}",
                        )
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("venue futures patrol %s failed: %s", venue, exc)

    async def position_patrol_loop(self, stop: asyncio.Event) -> None:
        runtime = self._h.config.get("runtime", {})
        interval = float(runtime.get("position_patrol_seconds", 60))
        patrol_list = sell_patrol_kline_intervals(self._h.config)
        logger.info(
            "Position patrol started (every %.0fs, sell alert klines %s)",
            interval,
            "+".join(patrol_list),
        )
        ticks = 0
        while not stop.is_set():
            try:
                # 约每 5 分钟把本地 open 仓对齐到交易所
                if ticks % max(1, int(300 / max(interval, 1))) == 0:
                    from trading.reconcile_positions import (
                        reconcile_local_positions_from_exchange,
                    )

                    await asyncio.to_thread(
                        reconcile_local_positions_from_exchange,
                        self._h.db,
                        self._h.config,
                        rest=self._h.rest,
                        monitor_ref=self._h,
                    )
                await self.run_position_patrol()
            except Exception as exc:
                logger.warning("Position patrol loop error: %s", exc)
            ticks += 1
            interval = float(self._h.config.get("runtime", {}).get("position_patrol_seconds", 60))
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def funding_settle_loop(self, stop: asyncio.Event) -> None:
        """按标准 8h 档位结算资金费（纸面）。"""
        interval = float(
            self._h.config.get("trading", {}).get("futures_paper", {}).get("funding_check_seconds", 60)
        )
        logger.info("Funding settle loop started (every %.0fs)", interval)
        while not stop.is_set():
            try:
                await self.maybe_settle_funding()
            except Exception as exc:
                logger.warning("Funding settle error: %s", exc)
            interval = float(
                self._h.config.get("trading", {})
                .get("futures_paper", {})
                .get("funding_check_seconds", 60)
            )
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def maybe_settle_funding(self) -> None:
        # 币安 Demo/实盘由交易所结算资金费，跳过本地扣减
        if is_binance_demo(self._h.config) or trading_mode(self._h.config) == "live":
            return
        if not self._h.futures_paper.enabled or not self._h.futures_paper.funding_enabled:
            return
        positions = self._h.futures_paper.get_open_positions()
        if not positions:
            return
        now = datetime.now(timezone.utc)
        ok, slot_key = should_settle_slot(now=now, last_settled_key=self._h.state.funding_last_slot)
        if not ok:
            return
        symbols = sorted({p["symbol"] for p in positions})
        rates: dict[str, float] = {}
        marks: dict[str, float] = {}
        for sym in symbols:
            try:
                raw = self._h.rest.get_premium_index(sym)
                if isinstance(raw, list):
                    raw = raw[0] if raw else {}
                info = parse_premium_index(raw)
                rates[sym] = float(info["last_funding_rate"])
                marks[sym] = float(info["mark_price"])
            except Exception as exc:
                logger.debug("premiumIndex %s failed: %s", sym, exc)
        if not rates:
            return
        with self._h.db.session() as conn:
            settled = self._h.futures_paper.settle_funding(
                conn, rates=rates, mark_prices=marks, timestamp=now, slot_key=slot_key
            )
        self._h.state.funding_last_slot = slot_key
        if settled:
            logger.info("Funding slot %s settled %d position(s)", slot_key, len(settled))
