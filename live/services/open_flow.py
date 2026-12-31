from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, TYPE_CHECKING

from core.alert_entry_context import (
    alert_follow_entry_cfg,
    chase_metric_intervals,
    check_long_pullback,
    note_long_pullback,
    short_tf_chase_metrics,
    update_long_pullback_peak,
)
from core.alert_intervals import buy_alert_confirm_interval, interval_minutes_for
from core.circuit_breaker import breaker_cfg, evaluate_breaker
from core.futures_signals import (
    check_short_exhaustion,
    note_pump_for_short,
    should_open_long_on_alert,
    technical_opens_enabled,
    update_pump_peak,
)
from core.futures_strategy import intents_from_technical
from core.models import AlertLevel, Candle, Market, ScoreBreakdown
from core.profit_management import chase_entry_adjustment, sector_of_symbol
from core.strategy_log import log_strategy_event
from core.symbol_universe import futures_open_allowed, ordinary_signal_symbol_allowed
from core.tradfi_stocks import (
    count_open_stock_positions,
    is_stock_perp,
    stock_open_gate,
)
from core.trend_context import alert_follow_long_ok
from exchanges.venue_exec import (
    extract_venue_buy_fill,
    place_venue_futures_market_open,
    place_venue_spot_market_buy,
    record_venue_fill_trade,
    record_venue_futures_trade,
    spot_buy_size_usdt,
)
from trading.models import TradeRecord

if TYPE_CHECKING:
    from live.ports import MonitorHost

logger = logging.getLogger("monitor.open")


class OpenFlowService:
    """开仓编排：告警跟多 / 技术面 / 衰竭空 → 执行器。"""

    def __init__(self, host: "MonitorHost") -> None:
        self._h = host

    async def emit_buy_from_alert(
        self,
        conn,
        *,
        symbol: str,
        market: Market,
        alert_type: str,
        level: AlertLevel,
        score: ScoreBreakdown,
        price: float,
        metrics,
        signal_time: datetime,
        alert_id: int | None,
        interval: str,
        quote_volume_24h: float | None = None,
        exchange: str = "binance",
        ) -> None:
        # 系统已收敛为仅币安合约：现货开仓路径永久关闭
        logger.debug(
            "Skip spot BUY path %s %s (futures-only mode)", symbol, alert_type
        )
        return

    def open_venue_spot_buy(
        self,
        conn,
        *,
        venue: str,
        symbol: str,
        price: float,
        signal_time: datetime,
        alert_type: str,
        alert_level: str,
        score: float,
        score_breakdown: dict[str, Any] | None = None,
        alert_id: int | None = None,
        ) -> TradeRecord | None:
        """已停用（仅币安合约）。"""
        return None
        base = symbol.upper()[:-4] if symbol.upper().endswith("USDT") else symbol.upper()
        quote = spot_buy_size_usdt(self._h.config)
        try:
            order = place_venue_spot_market_buy(
                self._h.exchange_traders,
                venue=venue,
                base=base,
                quote_usdt=quote,
            )
        except Exception as exc:
            logger.warning("Venue BUY %s on %s failed: %s", symbol, venue, exc)
            return None
        fill = extract_venue_buy_fill(
            order if isinstance(order, dict) else None,
            fallback_price=float(price or 0),
            fallback_quote=quote,
        )
        oid = str(fill.get("order_id") or "") or None
        px = float(fill.get("price") or 0)
        qty = float(fill.get("quantity") or 0)
        cost = float(fill.get("cost_usdt") or 0)
        status = str(fill.get("status") or "")
        if qty <= 0 or cost <= 0:
            logger.warning(
                "Venue BUY %s on %s not filled (status=%s oid=%s); skip trade log",
                symbol,
                venue,
                status or "?",
                oid,
            )
            return None
        breakdown = dict(score_breakdown or {})
        breakdown["venue"] = venue
        breakdown["venue_order_status"] = status or "filled"
        if oid:
            breakdown["venue_order_id"] = oid
        try:
            trade_id, order_no = record_venue_fill_trade(
                self._h.db,
                conn,
                venue=venue,
                symbol=symbol,
                price=px or float(price or 0),
                cost_usdt=cost,
                quantity=qty,
                signal_time=signal_time,
                alert_type=alert_type,
                alert_level=alert_level,
                score=score,
                score_breakdown=breakdown,
                exchange_order_id=oid,
                mode="venue",
            )
        except Exception as exc:
            logger.warning(
                "Venue BUY %s on %s filled but trade log failed: %s", symbol, venue, exc
            )
            return None
        if alert_id and order_no:
            try:
                self._h.db.link_alert_trade(conn, alert_id, order_no)
            except Exception:
                pass
        return TradeRecord(
            id=trade_id,
            symbol=symbol.upper(),
            side="buy",
            price=px or float(price or 0),
            quantity=qty,
            cost_usdt=cost,
            balance_after=0.0,
            position_id=None,
            order_no=order_no,
            fee_usdt=0.0,
        )

    async def emit_futures_from_alert(
        self,
        conn,
        *,
        symbol: str,
        market: Market,
        alert_type: str,
        level: AlertLevel,
        score: ScoreBreakdown,
        price: float,
        signal_time: datetime,
        alert_id: int | None,
        exchange: str = "binance",
        ) -> None:
        """合约开仓：可选跟多；泵告警记入衰竭开空候选。open_on_all 时多所都试。"""
        if not self._h.futures_paper.enabled:
            return
        if not ordinary_signal_symbol_allowed(self._h.config, symbol):
            logger.debug("Skip futures alert open %s: not in ordinary signal allowlist", symbol)
            return
        # 共振合并后 market 可能被改成 SPOT，仍用 alert_type 判断
        is_fut_alert = alert_type in ("PUMP_USDT_M", "RESONANCE") or market == Market.USDT_M
        if is_fut_alert:
            note_pump_for_short(
                self._h.state.futures_pump_store,
                symbol=symbol,
                price=price,
                score=score.total,
                signal_time=signal_time,
                alert_type=alert_type,
                config=self._h.config,
            )
        if should_open_long_on_alert(
            self._h.config,
            alert_type=alert_type,
            alert_level=level.value,
            score=score.total,
        ):
            rsi_v, chg_v, chase_meta = self._short_tf_chase_values(symbol, score)
            size_mult, chase_note = chase_entry_adjustment(
                side="LONG",
                rsi=rsi_v,
                change_1h_pct=chg_v,
                config=self._h.config,
            )
            if size_mult <= 0:
                logger.info(
                    "Skip chase LONG %s score=%.1f (%s)",
                    symbol,
                    score.total,
                    chase_note or "chase_entry",
                )
                note_long_pullback(
                    self._h.state.futures_long_pullback_store,
                    symbol=symbol,
                    price=price,
                    score=float(score.total),
                    signal_time=signal_time,
                    alert_type=alert_type,
                    alert_level=level.value,
                    reason=chase_note or "chase_entry",
                    config=self._h.config,
                    rsi=rsi_v,
                    change_1h_pct=chg_v,
                )
                log_strategy_event(
                    self._h.db,
                    event_type="open_skip",
                    symbol=symbol,
                    side="LONG",
                    alert_type=alert_type,
                    score=float(score.total),
                    price=float(price),
                    reason=chase_note or "chase_entry",
                    details={
                        "rsi": rsi_v,
                        "change_1h_pct": chg_v,
                        "size_mult": size_mult,
                        "alert_level": level.value,
                        "alert_id": alert_id,
                        "pullback_queued": True,
                        "chase_meta": chase_meta,
                        "score_details": {
                            k: score.details.get(k)
                            for k in ("rsi", "change_1h_pct", "pump_score", "entry_quality_delta")
                            if isinstance(score.details, dict)
                        },
                    },
                    event_time=signal_time,
                    exchange=exchange,
                )
                return
            htf_ok, htf_why = self._alert_follow_htf_ok(symbol)
            if not htf_ok:
                logger.info(
                    "Skip HTF LONG %s score=%.1f (%s)",
                    symbol,
                    score.total,
                    htf_why,
                )
                note_long_pullback(
                    self._h.state.futures_long_pullback_store,
                    symbol=symbol,
                    price=price,
                    score=float(score.total),
                    signal_time=signal_time,
                    alert_type=alert_type,
                    alert_level=level.value,
                    reason=htf_why,
                    config=self._h.config,
                    rsi=rsi_v,
                    change_1h_pct=chg_v,
                )
                log_strategy_event(
                    self._h.db,
                    event_type="open_skip",
                    symbol=symbol,
                    side="LONG",
                    alert_type=alert_type,
                    score=float(score.total),
                    price=float(price),
                    reason=htf_why,
                    details={
                        "rsi": rsi_v,
                        "change_1h_pct": chg_v,
                        "alert_level": level.value,
                        "alert_id": alert_id,
                        "pullback_queued": True,
                        "chase_meta": chase_meta,
                    },
                    event_time=signal_time,
                    exchange=exchange,
                )
                return
            reason = f"告警跟多 {alert_type}/{level.value} score={score.total:.1f}"
            if chase_note:
                reason = f"{reason} | {chase_note}"
            if htf_why:
                reason = f"{reason} | htf={htf_why}"
            self._h.state.futures_long_pullback_store.pop(symbol, None)
            await self.open_futures_intent(
                symbol=symbol,
                side="LONG",
                price=price,
                alert_type=alert_type,
                reason=reason,
                signal_time=signal_time,
                alert_level=level.value,
                score=score.total,
                alert_id=alert_id,
                preferred_exchange=exchange,
                size_mult=float(size_mult),
                entry_details={
                    "rsi": rsi_v,
                    "change_1h_pct": chg_v,
                    "size_mult": float(size_mult),
                    "chase_note": chase_note,
                    "htf": htf_why,
                    "alert_id": alert_id,
                    "chase_meta": chase_meta,
                },
            )

    def _fetch_klines(self, symbol: str, interval: str, *, limit: int = 80) -> list[Candle]:
        try:
            raw = self._h.rest.get_klines(symbol, interval, market="usdt_m", limit=limit)
            return [Candle.from_kline(k) for k in raw]
        except Exception as exc:
            logger.debug("alert entry klines %s %s failed: %s", symbol, interval, exc)
            return []

    def _short_tf_chase_values(
        self, symbol: str, score: ScoreBreakdown | None = None
    ) -> tuple[float | None, float | None, dict[str, Any]]:
        """优先用配置的短周期 RSI / 涨幅做追高过滤；失败时回退到打分明细。"""
        rsi_iv, chg_iv = chase_metric_intervals(self._h.config)
        candles_rsi = self._fetch_klines(symbol, rsi_iv, limit=80)
        candles_chg = (
            candles_rsi if chg_iv == rsi_iv else self._fetch_klines(symbol, chg_iv, limit=80)
        )
        meta = short_tf_chase_metrics(
            candles_rsi=candles_rsi,
            candles_change=candles_chg,
            rsi_interval_minutes=interval_minutes_for(rsi_iv),
            change_interval_minutes=interval_minutes_for(chg_iv),
        )
        rsi_v = meta.get("rsi")
        chg_v = meta.get("change_1h_pct")
        if (rsi_v is None or chg_v is None) and score is not None and isinstance(score.details, dict):
            if rsi_v is None:
                raw = score.details.get("rsi")
                try:
                    rsi_v = float(raw) if raw is not None else None
                except (TypeError, ValueError):
                    rsi_v = None
            if chg_v is None:
                raw = score.details.get("change_1h_pct")
                try:
                    chg_v = float(raw) if raw is not None else None
                except (TypeError, ValueError):
                    chg_v = None
            meta["fallback_score_details"] = True
        meta["rsi_interval"] = rsi_iv
        meta["change_interval"] = chg_iv
        return rsi_v, chg_v, meta

    def _alert_follow_htf_ok(self, symbol: str) -> tuple[bool, str]:
        """告警跟多：用确认周期判断趋势。短线簿关闭慢涨确认，仍可禁止明确下跌。"""
        entry = alert_follow_entry_cfg(self._h.config)
        htf_iv = str(entry.get("htf_confirm_interval") or buy_alert_confirm_interval(self._h.config))
        limit = int(entry.get("htf_kline_limit") or 140)
        candles = self._fetch_klines(symbol, htf_iv, limit=limit)
        entry_bars: list[Candle] | None = None
        if entry.get("require_mid_trend", False):
            entry_iv = str(entry.get("structure_interval") or "1h")
            entry_bars = self._fetch_klines(symbol, entry_iv, limit=80)
        return alert_follow_long_ok(
            trend_candles=candles,
            entry_candles=entry_bars,
            config=self._h.config,
        )

    async def maybe_open_long_pullback(
        self, symbol: str, price: float, *, signal_time: datetime | None = None
    ) -> None:
        """高分追高跳过后：短周期回撤 + RSI 降温再开多。"""
        if not self._h.futures_paper.enabled or price <= 0:
            return
        if not ordinary_signal_symbol_allowed(self._h.config, symbol):
            return
        store = self._h.state.futures_long_pullback_store
        if symbol not in store:
            return
        now = signal_time or datetime.now(timezone.utc)
        update_long_pullback_peak(store, symbol, price)
        # 接近回撤阈值时再拉短周期指标，避免每个 ticker 打 API
        prev = store.get(symbol) or {}
        peak = float(prev.get("peak_price") or 0)
        entry = alert_follow_entry_cfg(self._h.config)
        need = float((entry.get("pullback") or {}).get("min_pullback_pct", 3.0))
        rsi_v: float | None = None
        chg_v: float | None = None
        chase_meta: dict[str, Any] = {}
        if peak > 0 and price > 0:
            pb = (peak - price) / peak * 100.0
            if pb >= need * 0.85:
                rsi_v, chg_v, chase_meta = self._short_tf_chase_values(symbol)
        intent = check_long_pullback(
            store,
            symbol=symbol,
            price=price,
            now=now,
            config=self._h.config,
            rsi=rsi_v,
            change_1h_pct=chg_v,
        )
        if not intent:
            return
        htf_ok, htf_why = self._alert_follow_htf_ok(symbol)
        if not htf_ok:
            # 回撤到位但 HTF 仍空，继续挂着等或放弃由 max_wait 清理
            note_long_pullback(
                store,
                symbol=symbol,
                price=float(intent["peak_price"]),
                score=float(intent["score"]),
                signal_time=intent["signal_time"],
                alert_type=str(intent["alert_type"]),
                alert_level=str(intent["alert_level"]),
                reason=htf_why,
                config=self._h.config,
                rsi=rsi_v,
                change_1h_pct=chg_v,
            )
            logger.info("Skip pullback LONG %s: %s", symbol, htf_why)
            return
        reason = str(intent["reason"])
        if intent.get("chase_note"):
            reason = f"{reason} | {intent['chase_note']}"
        if htf_why:
            reason = f"{reason} | htf={htf_why}"
        await self.open_futures_intent(
            symbol=symbol,
            side="LONG",
            price=float(intent["price"]),
            alert_type=str(intent["alert_type"]),
            reason=reason,
            signal_time=now,
            alert_level=str(intent["alert_level"]),
            score=float(intent["score"]),
            size_mult=float(intent["size_mult"]),
            entry_details={
                "rsi": intent.get("rsi"),
                "change_1h_pct": intent.get("change_1h_pct"),
                "pullback_pct": intent.get("pullback_pct"),
                "peak_price": intent.get("peak_price"),
                "chase_meta": chase_meta,
                "htf": htf_why,
                "entry_mode": "alert_pullback",
            },
        )

    def _circuit_breaker_blocks(
        self,
        *,
        symbol: str,
        side: str,
        alert_type: str,
        score: float,
        price: float,
        now: datetime,
    ) -> bool:
        cb = breaker_cfg(self._h.config)
        if not cb.get("enabled", False) and not cb.get("manual_pause", False):
            return False
        run_id = str(getattr(self._h.futures_paper, "run_id", "live") or "live")
        with self._h.db.session() as conn:
            status = evaluate_breaker(conn, self._h.config, run_id=run_id, now=now)
            if not status.tripped:
                return False
            logger.info("Skip futures %s %s: %s", side, symbol, status.reason)
            log_strategy_event(
                self._h.db,
                conn,
                event_type="open_skip",
                symbol=symbol,
                side=side,
                alert_type=alert_type,
                score=float(score or 0),
                price=float(price),
                reason=f"账户熔断：{status.reason}",
                details=status.to_dict(),
                event_time=now,
            )
            notified_key = "circuit_breaker:notified"
            trip_id = f"{status.kind}:{status.until}"
            if self._h.db.get_runtime_state(conn, notified_key) != trip_id:
                self._h.db.set_runtime_state(conn, notified_key, trip_id)
                notify_risk = getattr(self._h.notify, "notify_risk", None)
                if callable(notify_risk):
                    notify_risk(f"【账户熔断】\n{status.reason}")
        return True

    def futures_venue_targets(self, preferred_exchange: str | None = None) -> list[str]:
        # 仅币安合约
        return ["binance"]

    def open_venue_futures(
        self,
        conn,
        *,
        venue: str,
        symbol: str,
        side: str,
        price: float,
        margin_usdt: float,
        signal_time: datetime,
        alert_type: str,
        alert_level: str,
        score: float,
        reason: str,
        alert_id: int | None = None,
        ) -> bool:
        """OKX/Bitget 合约所内开仓；只记流水，不建本地仓。"""
        base = symbol.upper()[:-4] if symbol.upper().endswith("USDT") else symbol.upper()
        lev = int(
            getattr(self._h.futures_paper, "default_leverage", 0)
            or (self._h.config.get("trading", {}).get("futures_paper", {}) or {}).get(
                "default_leverage", 5
            )
        )
        try:
            order = place_venue_futures_market_open(
                self._h.exchange_traders,
                venue=venue,
                base=base,
                side=side,
                margin_usdt=margin_usdt,
                leverage=lev,
                price=price,
            )
        except Exception as exc:
            logger.warning("Venue FUT %s %s on %s failed: %s", side, symbol, venue, exc)
            return False
        fill = extract_venue_buy_fill(
            order if isinstance(order, dict) else None,
            fallback_price=float(price or 0),
            fallback_quote=float(margin_usdt or 0),
        )
        qty = float(fill.get("quantity") or 0)
        px = float(fill.get("price") or price or 0)
        cost = float(fill.get("cost_usdt") or margin_usdt or 0)
        oid = str(fill.get("order_id") or "") or None
        if qty <= 0:
            logger.warning(
                "Venue FUT %s %s on %s not filled (status=%s)",
                side,
                symbol,
                venue,
                fill.get("status"),
            )
            return False
        try:
            trade_id, order_no = record_venue_futures_trade(
                self._h.db,
                conn,
                venue=venue,
                symbol=symbol,
                side=side,
                price=px,
                cost_usdt=cost,
                quantity=qty,
                signal_time=signal_time,
                alert_type=alert_type,
                alert_level=alert_level,
                score=score,
                score_breakdown={
                    "venue": venue,
                    "reason": reason,
                    "venue_order_status": fill.get("status"),
                },
                exchange_order_id=oid,
            )
        except Exception as exc:
            logger.warning("Venue FUT log %s %s failed: %s", venue, symbol, exc)
            return False
        if alert_id and order_no:
            try:
                self._h.db.link_alert_trade(conn, alert_id, order_no)
            except Exception:
                pass
        rec = TradeRecord(
            id=trade_id,
            symbol=symbol.upper(),
            side="open_long" if str(side).upper() == "LONG" else "open_short",
            price=px,
            quantity=qty,
            cost_usdt=cost,
            balance_after=0.0,
            position_id=None,
            order_no=order_no,
            fee_usdt=0.0,
        )
        logger.info(
            "Venue FUT OPEN %s %s on %s @ %s margin≈%s [%s] (%s)",
            side,
            symbol,
            venue,
            px,
            cost,
            order_no,
            reason,
        )
        self._h.notify.notify_trade(
            action="open",
            symbol=symbol,
            market="usdt_m",
            side=side,
            price=px,
            rec=rec,
            alert_type=alert_type,
            reason=f"{reason} @{venue}",
        )
        return True

    async def open_futures_intent(
        self,
        *,
        symbol: str,
        side: str,
        price: float,
        alert_type: str,
        reason: str,
        signal_time: datetime | None = None,
        alert_level: str = "A",
        score: float = 0.0,
        alert_id: int | None = None,
        size_mult: float = 1.0,
        max_hold_hours: float | None = None,
        preferred_exchange: str | None = None,
        entry_details: dict | None = None,
        ) -> bool:
        if not self._h.futures_paper.enabled:
            return False
        # 合约开仓统一用合约价（避免现货/共振路径传入现货价）
        fpx = self._h.listings.resolve_binance_price(symbol, market="usdt_m")
        if fpx > 0:
            price = fpx
        if price <= 0:
            return False
        now = signal_time or datetime.now(timezone.utc)

        if self._circuit_breaker_blocks(
            symbol=symbol, side=side, alert_type=alert_type, score=score, price=price, now=now
        ):
            return False

        if not futures_open_allowed(self._h.config, symbol, alert_type):
            reason_skip = f"普通信号名单外，跳过开仓({symbol})"
            logger.info("Skip futures open %s %s: %s", side, symbol, reason_skip)
            log_strategy_event(
                self._h.db,
                event_type="open_skip",
                symbol=symbol,
                side=side,
                alert_type=alert_type,
                score=float(score or 0),
                price=float(price),
                reason=reason_skip,
                details={"allowlist": True, **(entry_details or {})},
                event_time=now,
            )
            return False

        # TradFi 股票永续：更严格门禁（路径/分数/成交额/仓位数）
        qvol = None
        try:
            qvol = float(self._h.state.volume_cache.get(symbol) or 0) or None
        except (TypeError, ValueError):
            qvol = None
        open_stock_n = None
        if is_stock_perp(symbol):
            try:
                open_stock_n = count_open_stock_positions(
                    self._h.futures_paper.get_open_positions()
                )
            except Exception:
                open_stock_n = None
        stock_ok, stock_reason, stock_mult = stock_open_gate(
            symbol,
            config=self._h.config,
            alert_type=alert_type,
            score=float(score or 0),
            quote_volume_24h=qvol,
            open_stock_count=open_stock_n,
        )
        if not stock_ok:
            logger.info("Skip stock futures %s %s: %s", side, symbol, stock_reason)
            log_strategy_event(
                self._h.db,
                event_type="open_skip",
                symbol=symbol,
                side=side,
                alert_type=alert_type,
                score=float(score or 0),
                price=float(price),
                reason=stock_reason,
                details={
                    "size_mult": size_mult,
                    "quote_volume_24h": qvol,
                    "open_stock_count": open_stock_n,
                    **(entry_details or {}),
                },
                event_time=now,
            )
            return False
        if is_stock_perp(symbol) and stock_mult and abs(float(stock_mult) - 1.0) > 1e-9:
            size_mult = float(size_mult or 1.0) * float(stock_mult)

        base = float(
            getattr(self._h.futures_paper, "fixed_margin_usdt", 0)
            or (self._h.config.get("trading", {}).get("futures_paper", {}) or {}).get(
                "fixed_margin_usdt", 100
            )
        )
        margin = base
        rot = (
            self._h.config.get("trading", {})
            .get("profit_management", {})
            .get("sector_rotation", {})
            or {}
        )
        # 股票不参与加密热点板块加仓
        if rot.get("enabled", True) and not is_stock_perp(symbol):
            sec = sector_of_symbol(symbol)
            ranked = sorted(self._h.state.sector_heat.items(), key=lambda kv: kv[1], reverse=True)
            hot = [
                k
                for k, v in ranked[: int(rot.get("top_n_sectors", 2))]
                if v >= float(rot.get("min_avg_change_pct", 3)) and k != "other"
            ]
            if sec in hot:
                margin = base * float(rot.get("size_mult", 1.15))
        # 快进快出单默认缩小仓位（风险厌恶）
        if size_mult and abs(float(size_mult) - 1.0) > 1e-9:
            margin = float(margin) * float(size_mult)

        # 硬性名义区间 [min_notional, max_notional]（默认 100–500U）
        from trading.futures_size import (
            apply_futures_notional_bounds,
            futures_notional_bounds,
        )

        lev = int(
            getattr(self._h.futures_paper, "default_leverage", 0)
            or (self._h.config.get("trading", {}).get("futures_paper", {}) or {}).get(
                "default_leverage", 5
            )
            or 5
        )
        min_n, max_n = futures_notional_bounds(self._h.config)
        sized = apply_futures_notional_bounds(
            margin_usdt=float(margin),
            leverage=lev,
            min_notional_usdt=min_n,
            max_notional_usdt=max_n,
        )
        if sized is None:
            reason_skip = (
                f"名义仓位低于硬性下限 {min_n:.0f}U "
                f"(margin={float(margin):.2f}×{lev}x)"
            )
            logger.info("Skip futures %s %s: %s", side, symbol, reason_skip)
            log_strategy_event(
                self._h.db,
                event_type="open_skip",
                symbol=symbol,
                side=side,
                alert_type=alert_type,
                score=float(score or 0),
                price=float(price),
                reason=reason_skip,
                details={
                    "margin_usdt": float(margin),
                    "leverage": lev,
                    "min_notional_usdt": min_n,
                    "max_notional_usdt": max_n,
                    "size_mult": size_mult,
                    **(entry_details or {}),
                },
                event_time=now,
            )
            return False
        margin, _notional = sized

        opened_any = False
        targets = self.futures_venue_targets(preferred_exchange)
        with self._h.db.session() as conn:
            for venue in targets:
                if venue != "binance":
                    if self.open_venue_futures(
                        conn,
                        venue=venue,
                        symbol=symbol,
                        side=side,
                        price=price,
                        margin_usdt=margin,
                        signal_time=now,
                        alert_type=alert_type,
                        alert_level=alert_level,
                        score=score,
                        reason=reason,
                        alert_id=alert_id,
                    ):
                        opened_any = True
                    continue
                try:
                    rec = self._h.futures_paper.open_position(
                        conn,
                        symbol=symbol,
                        side=side,
                        price=price,
                        margin_usdt=margin,
                        signal_time=now,
                        alert_type=alert_type,
                        alert_level=alert_level,
                        score=score,
                    )
                except ValueError as exc:
                    logger.info("Skip futures %s %s: %s", side, symbol, exc)
                    log_strategy_event(
                        self._h.db,
                        conn,
                        event_type="open_skip",
                        symbol=symbol,
                        side=side,
                        alert_type=alert_type,
                        score=float(score),
                        price=float(price),
                        reason=str(exc),
                        details={
                            "margin_usdt": margin,
                            "size_mult": size_mult,
                            **(entry_details or {}),
                        },
                        event_time=now,
                    )
                    continue
                if not rec:
                    log_strategy_event(
                        self._h.db,
                        conn,
                        event_type="open_fail",
                        symbol=symbol,
                        side=side,
                        alert_type=alert_type,
                        score=float(score),
                        price=float(price),
                        reason="open_position returned empty",
                        details={"margin_usdt": margin, **(entry_details or {})},
                        event_time=now,
                    )
                    continue
                opened_any = True
                log_strategy_event(
                    self._h.db,
                    conn,
                    event_type="open",
                    symbol=symbol,
                    side=side,
                    alert_type=alert_type,
                    score=float(score),
                    price=float(getattr(rec, "price", None) or price),
                    position_id=int(rec.position_id) if rec.position_id is not None else None,
                    reason=reason,
                    details={
                        "margin_usdt": margin,
                        "quantity": getattr(rec, "quantity", None),
                        "order_no": getattr(rec, "order_no", None),
                        "alert_level": alert_level,
                        "size_mult": size_mult,
                        **(entry_details or {}),
                    },
                    event_time=now,
                    run_id=getattr(self._h.futures_paper, "run_id", None),
                )
                if rec.position_id is not None and (
                    max_hold_hours is not None or str(alert_type).startswith("FUT_SCALP")
                ):
                    self._h.db.set_runtime_state(
                        conn,
                        f"pos_meta:{rec.position_id}",
                        {
                            "style": "scalp" if str(alert_type).startswith("FUT_SCALP") else "structure",
                            "alert_type": alert_type,
                            "max_hold_hours": float(
                                max_hold_hours
                                if max_hold_hours is not None
                                else (
                                    (self._h.config.get("trading") or {})
                                    .get("scalp_reversal", {})
                                    .get(
                                        "rebound_long" if side == "LONG" else "exhaustion_short",
                                        {},
                                    )
                                    .get("max_hold_hours", 4)
                                )
                            ),
                        },
                    )
                if alert_id:
                    self._h.db.link_alert_trade(conn, alert_id, rec.order_no)
                trade_side = "open_long" if side == "LONG" else "open_short"
                logger.info(
                    "FUT OPEN %s %s @ %s margin=%s [%s] (%s)",
                    side,
                    symbol,
                    price,
                    rec.cost_usdt,
                    rec.order_no,
                    reason,
                )
                self._h.notify.notify_trade(
                    action="open",
                    symbol=symbol,
                    market="usdt_m",
                    side=side,
                    price=price,
                    rec=rec,
                    alert_type=alert_type,
                    reason=reason,
                )
                self._h.notify.push_dashboard_event(
                    {
                        "type": "trade",
                        "data": {
                            "side": trade_side,
                            "symbol": symbol,
                            "price": price,
                            "balance": rec.balance_after,
                            "order_no": rec.order_no,
                        },
                    }
                )
        return opened_any

    def short_follow_confirm_hints(self, symbol: str) -> tuple[float | None, bool]:
        """打分跟空确认：最近 K 线 RSI + 轻量看跌形态（失败则忽略，不影响主路径）。"""
        try:
            raw = self._h.rest.get_klines(symbol, "5m", market="usdt_m", limit=40)
            candles = [Candle.from_kline(k) for k in raw]
            if len(candles) < 20:
                return None, False
            import numpy as np
            from core.indicators import rsi as rsi_fn
            from core.patterns.builtin import detect_patterns

            closes = np.array([c.close for c in candles], dtype=float)
            period = int(self._h.config.get("indicators", {}).get("rsi_period", 14))
            r = rsi_fn(closes, period)
            rsi_v = float(r[-1]) if len(r) and not np.isnan(r[-1]) else None
            bear_ids = [
                "shooting_star",
                "long_upper_shadow",
                "dark_cloud_cover",
                "evening_star",
                "hanging_man",
            ]
            hits = detect_patterns(candles, bear_ids, {}, {})
            bear = any(h.direction == "bear" for h in hits)
            return rsi_v, bear
        except Exception as exc:
            logger.debug("short confirm hints %s failed: %s", symbol, exc)
            return None, False

    async def maybe_open_short_exhaustion(
        self, symbol: str, price: float, *, signal_time: datetime | None = None
    ) -> None:
        if not self._h.futures_paper.enabled or price <= 0:
            return
        if not ordinary_signal_symbol_allowed(self._h.config, symbol):
            return
        # 实盘用当前时间；回放传入历史时钟，与冷却 / 成交一致
        now = signal_time or datetime.now(timezone.utc)
        update_pump_peak(self._h.state.futures_pump_store, symbol, price)
        # 回撤接近阈值时再拉 K 线打分，避免每个 ticker 打 API
        prev = self._h.state.futures_pump_store.get(symbol)
        rsi_v: float | None = None
        bear = False
        if prev:
            peak = float(prev.get("peak_price") or 0)
            need = float(
                (self._h.config.get("trading") or {})
                .get("futures_paper", {})
                .get("open_triggers", {})
                .get("short", {})
                .get("pullback_pct", 6)
            )
            if peak > 0 and price > 0:
                pb = (peak - price) / peak * 100
                if pb >= need * 0.85:
                    rsi_v, bear = self.short_follow_confirm_hints(symbol)
        intent = check_short_exhaustion(
            self._h.state.futures_pump_store,
            symbol=symbol,
            price=price,
            now=now,
            config=self._h.config,
            rsi=rsi_v,
            bear_pattern=bear,
        )
        if not intent:
            return
        await self.open_futures_intent(
            symbol=symbol,
            side="SHORT",
            price=price,
            alert_type=intent.alert_type,
            reason=intent.reason,
            signal_time=now,
            score=float(intent.score or 0),
            size_mult=float(getattr(intent, "size_mult", 1.0) or 1.0),
            max_hold_hours=getattr(intent, "max_hold_hours", None),
            entry_details=dict(intent.details or {}),
        )

    async def maybe_open_futures_technical(
        self,
        symbol: str,
        price: float,
        *,
        quote_volume_24h: float | None = None,
        change_1m_pct: float = 0.0,
        change_5m_pct: float = 0.0,
        signal_time: datetime | None = None,
    ) -> None:
        if not self._h.futures_paper.enabled or not technical_opens_enabled(self._h.config):
            return
        if not ordinary_signal_symbol_allowed(self._h.config, symbol):
            return
        tech = self._h.config.get("trading", {}).get("futures_paper", {}).get("technical", {}) or {}
        min_qvol = float(tech.get("min_quote_volume_24h", 5_000_000))
        min_move = float(tech.get("min_move_pct", 1.0))
        # 股票永续：更高成交额门槛，避免广谱标的空转扫 K 线
        if is_stock_perp(symbol):
            from core.tradfi_stocks import stock_perps_cfg

            scfg = stock_perps_cfg(self._h.config)
            if not bool(scfg.get("enabled", True)) or not bool(scfg.get("allow_technical", True)):
                return
            min_qvol = max(min_qvol, float(scfg.get("min_quote_volume_24h", 30_000_000)))
            min_move = max(min_move, float(scfg.get("min_move_pct", 1.5)))
        qvol = float(quote_volume_24h or 0)
        tracked = symbol in self._h.state.futures_pump_store or symbol in self._h.state.hot_symbols
        if qvol < min_qvol and not tracked:
            return
        if abs(change_1m_pct) < min_move and abs(change_5m_pct) < min_move and not tracked:
            return
        cooldown = float(tech.get("cooldown_minutes", 45))
        # 实盘使用当前时间；历史回放的冷却、熔断及成交共用同一个信号时钟。
        now = signal_time or datetime.now(timezone.utc)
        last = self._h.state.futures_tech_last.get(symbol)
        if last and (now - last).total_seconds() < cooldown * 60:
            return
        # 入场结构 + 趋势确认（也可配置 intervals 逐个评估）。短线簿默认只有 5m。
        intervals = list(tech.get("intervals") or [tech.get("interval") or "5m"])
        entry_iv = str(intervals[0])
        trend_iv = str(intervals[1] if len(intervals) > 1 else intervals[0])
        limit = int(tech.get("kline_limit", 120))
        try:
            raw = self._h.rest.get_klines(symbol, entry_iv, market="usdt_m", limit=limit)
            candles = [Candle.from_kline(k) for k in raw]
            trend_candles = candles
            if trend_iv != entry_iv:
                raw_t = self._h.rest.get_klines(
                    symbol, trend_iv, market="usdt_m", limit=limit
                )
                trend_candles = [Candle.from_kline(k) for k in raw_t]
        except Exception as exc:
            logger.debug("Futures tech klines %s failed: %s", symbol, exc)
            return
        if len(candles) < 40:
            return
        # 仅在成功拉到 K 线后再记冷却，避免空转烧掉评估窗口
        self._h.state.futures_tech_last[symbol] = now
        intents = intents_from_technical(
            candles,
            self._h.config,
            symbol=symbol,
            price=price,
            trend_candles=trend_candles,
        )
        # 4h 只做大趋势确认，不用 4h 单独开单（1h 找点位）
        mtf = (self._h.config.get("trading") or {}).get("mtf") or {}
        allow_htf_entry = bool(mtf.get("allow_htf_alone_entry", False))
        if (
            allow_htf_entry
            and not intents
            and trend_iv != entry_iv
            and len(trend_candles) >= 40
        ):
            intents = intents_from_technical(
                trend_candles,
                self._h.config,
                symbol=symbol,
                price=price,
                trend_candles=trend_candles,
            )
        long_on = (
            self._h.config.get("trading", {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("long", {})
            .get("enabled", True)
        )
        short_on = (
            self._h.config.get("trading", {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("short", {})
            .get("enabled", True)
        )
        for intent in intents:
            if intent.side == "LONG" and not long_on:
                continue
            if intent.side == "SHORT" and not short_on:
                continue
            await self.open_futures_intent(
                symbol=symbol,
                side=intent.side,
                price=float(intent.price or price),
                alert_type=intent.alert_type,
                reason=intent.reason,
                signal_time=now,
                score=float(intent.score or 0),
                size_mult=float(getattr(intent, "size_mult", 1.0) or 1.0),
                max_hold_hours=getattr(intent, "max_hold_hours", None),
            )
