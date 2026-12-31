from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import httpx

from api.serializers import alert_signal_to_dict
from core.models import AlertLevel, AlertSignal, Market, ScoreBreakdown
from core.pump_detector import compute_pump_metrics
from core.symbol_registry import SymbolRegistry
from core.upbit_listing import UpbitListingEvent, format_upbit_telegram
from exchanges import ExchangeId, MarketKind as XMarketKind
from exchanges.alert_route import attach_venue_to_signal
from notifier.telegram import notify_signal, send_telegram
from trading.models import TradeSignal

if TYPE_CHECKING:
    from live.ports import MonitorHost

logger = logging.getLogger("monitor.listing")


class ListingService:
    """上币/公告信号轮询与路由开仓。"""

    def __init__(self, host: "MonitorHost") -> None:
        self._h = host
        self._upbit_notified: set[str] = set()

    async def poll_listings(self) -> None:
        while True:
            interval = self._h.config.get("listing", {}).get("poll_interval_seconds", 180)
            try:
                binance = self._h.config.get("binance") or {}
                with httpx.Client(timeout=15) as client:
                    spot = SymbolRegistry.fetch_spot_symbols(
                        client, str(binance.get("spot_base_url") or "https://api.binance.com")
                    )
                    try:
                        fut = SymbolRegistry.fetch_futures_symbols(
                            client,
                            str(binance.get("futures_base_url") or "https://fapi.binance.com"),
                        )
                    except Exception as exc:
                        logger.warning("Futures listing exchangeInfo failed: %s", exc)
                        fut = set()
                new_spot = self._h.registry.diff("spot", spot)
                for sym in new_spot:
                    ev = self._h.listing.check_new_trading(sym, "spot")
                    await self.emit_listing(ev)
                if fut:
                    new_fut = self._h.registry.diff("usdt_m", fut)
                    for sym in new_fut:
                        # 合约新 TRADING：告警并用合约价尝试开多
                        ev = self._h.listing.check_new_trading(sym, "usdt_m")
                        await self.emit_listing(ev)
                for ev in self._h.listing.poll_announcements(spot):
                    await self.emit_listing(ev)
            except Exception as exc:
                logger.warning("Listing poll error: %s", exc)
            await asyncio.sleep(interval)

    async def poll_upbit_listings(self) -> None:
        """Upbit 上币公告 → 必推一次 TG；币安有对则强制开现货+合约。

        notice id 写入 seen 后后续轮询静默，不会因反复拉到同一公告重复推送。
        VPS 机房 IP 被 Cloudflare 硬拦时指数退避，避免 5s 连打刷屏。
        """
        fail_streak = 0
        while True:
            cfg = self._h.config.get("upbit") or {}
            interval = float(cfg.get("poll_interval_seconds", 5))
            if not bool(cfg.get("enabled", True)):
                await asyncio.sleep(max(interval, 1.0))
                continue
            try:
                events = self._h.upbit.poll()
                fail_streak = 0
                await self.process_upbit_batch(self._h.upbit, events)
                self._h.upbit_listing_source.note_cms_ok()
            except Exception as exc:
                fail_streak += 1
                self._h.upbit_listing_source.note_cms_error(str(exc))
                backoff = min(
                    float(cfg.get("error_backoff_max_seconds", 300)),
                    interval * (2 ** min(fail_streak, 6)),
                )
                if fail_streak == 1 or fail_streak % 5 == 0:
                    logger.warning(
                        "Upbit listing poll error (streak=%s), backoff %.0fs: %s%s",
                        fail_streak,
                        backoff,
                        exc,
                        " — set upbit.proxy / UPBIT_HTTPS_PROXY if CF blocks this IP"
                        if "403" in str(exc) or "429" in str(exc)
                        else "",
                    )
                await asyncio.sleep(max(backoff, interval))
                continue
            await asyncio.sleep(max(interval, 1.0))

    async def poll_upbit_x_listings(self) -> None:
        """Upbit 官方 X (@Official_Upbit) 上币帖 → 与 CMS 同路径强制开仓。

        用于绕过 VPS 上 api-manager.upbit.com 的 Cloudflare 403。
        """
        while True:
            cfg = self._h.config.get("upbit") or {}
            xcfg = (cfg.get("x") or {}) if isinstance(cfg.get("x"), dict) else {}
            interval = float(xcfg.get("poll_interval_seconds", cfg.get("poll_interval_seconds", 15)))
            if not bool(cfg.get("enabled", True)) or not bool(xcfg.get("enabled", True)):
                await asyncio.sleep(max(interval, 5.0))
                continue
            try:
                events = self._h.upbit_x.poll()
                await self.process_upbit_batch(self._h.upbit_x, events)
                self._h.upbit_listing_source.note_social_ok()
            except Exception as exc:
                self._h.upbit_listing_source.note_social_error(str(exc))
                logger.warning("Upbit X listing poll error: %s", exc)
            await asyncio.sleep(max(interval, 5.0))

    async def process_upbit_batch(self, detector, events: list[UpbitListingEvent]) -> None:
        """逐条处理同一批公告；某条失败只把它留给下轮重试，其余照常处理。"""
        by_notice: dict[str, list[UpbitListingEvent]] = {}
        for ev in events or []:
            by_notice.setdefault(ev.notice_id, []).append(ev)
        remaining = set(by_notice)
        errors: list[str] = []
        try:
            for notice_id, notice_events in by_notice.items():
                try:
                    await self.emit_upbit_notice(notice_events)
                    detector.mark_emitted([notice_id])
                    self._upbit_notified.discard(notice_id)
                except Exception as exc:
                    logger.warning(
                        "Upbit notice %s failed, will retry: %s", notice_id, exc
                    )
                    errors.append(f"{notice_id}: {exc}")
                    continue
                remaining.discard(notice_id)
        finally:
            # 取消或异常时也要释放，否则后续公告会一直卡在 pending。
            if remaining:
                detector.release_pending(sorted(remaining))
        if errors:
            raise RuntimeError("; ".join(errors))

    async def emit_upbit_notice(self, events: list[UpbitListingEvent]) -> None:
        """同一 notice：TG 推一次；多所择优/回退开仓（币安没有则 OKX/Bitget）。"""
        if not events:
            return
        self._h._sync_upbit_source_flags()
        cfg = self._h.config.get("upbit") or {}
        # 现货已全局关闭；是否强制开合约以信号源 force_open 为准（同步 upbit.open_futures）
        open_fut = bool(self._h.signal_sources.wants_force_open("upbit_listing"))
        head = events[0]
        max_age = float(cfg.get("max_force_open_age_seconds", 7200))
        published = head.published_at
        if open_fut and published is not None and max_age > 0:
            age = (datetime.now(timezone.utc) - published).total_seconds()
            if age > max_age:
                logger.warning(
                    "Upbit listing %s is %.0fs old, alert only, skip force open",
                    head.notice_id,
                    age,
                )
                open_fut = False
        logger.info(
            "Upbit listing emit %s bases=%s",
            head.notice_id,
            ",".join(ev.base for ev in events),
        )

        venue_lines: list[str] = []
        rows: list[tuple[str, bool, bool]] = []
        for ev in events:
            symbol = f"{ev.base}USDT"
            avail = self._h.exchange_router.availability(ev.base)
            on_binance_spot = any(
                a.exchange == ExchangeId.BINANCE and a.spot for a in avail
            )
            on_binance_fut = any(
                a.exchange == ExchangeId.BINANCE and a.futures for a in avail
            )
            rows.append((symbol, on_binance_spot, on_binance_fut))
            parts = []
            for a in avail:
                parts.append(
                    f"{a.exchange.value}[s={'Y' if a.spot else 'N'}/"
                    f"f={'Y' if a.futures else 'N'}]"
                )
            venue_lines.append(f"• {ev.base}: " + " ".join(parts))

        notice_id = str(head.notice_id)
        if bool(cfg.get("telegram_alert", True)) and not self._upbit_notice_started(
            notice_id, events
        ):
            send_telegram(
                format_upbit_telegram(
                    title=head.title,
                    url=head.url,
                    rows=rows,
                    venue_lines=venue_lines,
                ),
                self._h.config,
            )
            self._upbit_notified.add(notice_id)

        score = ScoreBreakdown(total=100, catalyst=100)
        dedupe_window = float(cfg.get("same_base_dedupe_seconds", 86400))
        errors: list[str] = []
        for ev, (symbol, on_spot, _on_fut) in zip(events, rows):
            base = ev.base.upper()
            key = self._upbit_state_key(notice_id, base)
            try:
                state = self._read_upbit_state(key)
                signal = None
                bal = 0.0
                if state is None:
                    signal = AlertSignal(
                        symbol=symbol,
                        market=Market.SPOT if on_spot else Market.USDT_M,
                        alert_type="UPBIT_LISTING",
                        level=AlertLevel.S,
                        score=score,
                        price=0.0,
                        metrics=compute_pump_metrics(
                            [], Market.SPOT, self._h.config.get("pump", {})
                        ),
                        signal_time=ev.detected_at,
                        message=(
                            f"🇰🇷[UPBIT] {ev.title}\n"
                            + "\n".join(venue_lines)
                            + f"\n{ev.url}"
                        ),
                        signal_source="upbit_listing",
                    )
                    self._h.alert_manager.should_emit(signal)
                    attach_venue_to_signal(signal, self._h.exchange_router)
                    bal = self._h.paper.get_balance()

                # 告警和「已下单」标记在下单前提交：
                # open_futures_intent 用自己的连接记账，外层持有写锁会让成交后的记账失败。
                claimed = False
                db = self._h.db
                with db.session() as conn:
                    db.lock_for_write(conn)
                    state = db.get_runtime_state(conn, key)
                    if state is None and signal is not None:
                        alert_id = self._h.alert_manager.log_alert(conn, signal, run_id="live")
                        state = {"alert_id": alert_id, "open": ""}
                    else:
                        signal = None
                    alert_id = state.get("alert_id")
                    if open_fut and not state.get("open"):
                        last_key = f"upbit_open_last:{base}"
                        last = db.get_runtime_state(conn, last_key)
                        now_ts = datetime.now(timezone.utc).timestamp()
                        if (
                            last
                            and dedupe_window > 0
                            and last.get("notice_id") != notice_id
                            and now_ts - float(last.get("at") or 0) < dedupe_window
                        ):
                            state["open"] = "duplicate"
                            logger.warning(
                                "Upbit listing %s %s: already handled by notice %s, skip open",
                                notice_id,
                                symbol,
                                last.get("notice_id"),
                            )
                        else:
                            state["open"] = "claimed"
                            db.set_runtime_state(
                                conn, last_key, {"notice_id": notice_id, "at": now_ts}
                            )
                            claimed = True
                    db.set_runtime_state(conn, key, state)
            except Exception as exc:
                # 尚未下单，交给下一轮重试。
                logger.warning("Upbit listing %s %s prepare failed: %s", notice_id, symbol, exc)
                errors.append(f"{symbol}: {exc}")
                continue

            if signal is not None:
                self._h.state.stats["alerts"] += 1
                try:
                    self._h.notify.push_dashboard_event(
                        {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
                    )
                except Exception as exc:
                    logger.warning("Upbit dashboard push failed %s: %s", symbol, exc)

            if not claimed:
                if state.get("open") == "claimed":
                    logger.info(
                        "Upbit listing %s %s: open already attempted, skip", notice_id, symbol
                    )
                elif not state.get("open"):
                    logger.info(
                        "Upbit listing %s: no venue available/open failed (%s)",
                        symbol,
                        ev.title[:80],
                    )
                continue

            # 下单只尝试一次：异常时交易所可能已经成交，重试会叠仓。
            symbol = f"{ev.base.upper()}USDT"
            holds = getattr(self._h.futures_paper, "exchange_holds", None)
            if callable(holds) and holds(symbol, "LONG"):
                logger.warning(
                    "Upbit listing %s %s: exchange already holds or position unknown, skip open",
                    notice_id,
                    symbol,
                )
                continue
            try:
                opened = await self.upbit_open_routed(
                    None,
                    base=ev.base,
                    market=XMarketKind.USDT_M,
                    score=score,
                    signal_time=ev.detected_at,
                    alert_id=alert_id,
                    title=ev.title,
                )
            except Exception as exc:
                logger.error(
                    "Upbit listing %s %s open errored, not retrying: %s",
                    notice_id,
                    symbol,
                    exc,
                    exc_info=True,
                )
                try:
                    self._h.notify.notify_risk(
                        f"【Upbit 开仓异常】{symbol}\n{exc}\n"
                        "不会自动重试，请检查交易所持仓。"
                    )
                except Exception:
                    logger.warning("Upbit risk notify failed %s", symbol)
                continue
            if not opened:
                logger.info(
                    "Upbit listing %s: no venue available/open failed (%s)",
                    symbol,
                    ev.title[:80],
                )
        if errors:
            raise RuntimeError("; ".join(errors))

    @staticmethod
    def _upbit_state_key(notice_id: str, base: str) -> str:
        return f"upbit_emit:{notice_id}:{base.upper()}"

    def _read_upbit_state(self, key: str) -> dict | None:
        with self._h.db.session() as conn:
            return self._h.db.get_runtime_state(conn, key)

    def _upbit_notice_started(self, notice_id: str, events: list[UpbitListingEvent]) -> bool:
        if notice_id in self._upbit_notified:
            return True
        try:
            with self._h.db.session() as conn:
                return any(
                    self._h.db.get_runtime_state(
                        conn, self._upbit_state_key(notice_id, ev.base)
                    )
                    is not None
                    for ev in events
                )
        except Exception as exc:
            # 读库失败也先把 TG 告警发出去。
            logger.warning("Upbit notice state read failed %s: %s", notice_id, exc)
            return False

    async def upbit_open_routed(
        self,
        conn,
        *,
        base: str,
        market: XMarketKind,
        score: ScoreBreakdown,
        signal_time: datetime,
        alert_id: int | None,
        title: str,
        ) -> bool:
        """多所择优开仓：有交易对的所里选最优 ask；币安走现有 paper/futures，其它所记路由并可选 demo 实下。"""
        route = self._h.exchange_router.pick_entry(base, market)
        if not route:
            return False
        symbol = f"{base.upper()}USDT"
        price = float(route.quote.buy_price)
        ex = route.exchange
        reason = f"Upbit→{ex.value} {market.value} ({route.reason}) {title[:60]}"
        logger.info(
            "Upbit route %s %s → %s %s @ %s (%s)",
            base,
            market.value,
            ex.value,
            route.quote.native_symbol,
            price,
            route.reason,
        )

        if market == XMarketKind.SPOT:
            if not getattr(self._h.paper, "enabled", False) and ex == ExchangeId.BINANCE:
                logger.info("Skip Binance spot open %s: spot trading disabled", symbol)
                return False
            # 非币安：只所内实下，禁止本地开仓
            if ex != ExchangeId.BINANCE:
                if ex not in self._h.exchange_traders:
                    logger.warning("Upbit route %s: no trading client", ex.value)
                    return False
                rec = self._h.open_flow.open_venue_spot_buy(
                    conn,
                    venue=ex.value,
                    symbol=symbol,
                    price=price,
                    signal_time=signal_time,
                    alert_type="UPBIT_LISTING",
                    alert_level="S",
                    score=float(score.total),
                    score_breakdown=score.to_dict() if hasattr(score, "to_dict") else {},
                    alert_id=alert_id,
                )
                if rec:
                    self._h.notify.notify_trade(
                        action="open",
                        symbol=symbol,
                        market="spot",
                        side="BUY",
                        price=price,
                        rec=rec,
                        alert_type="UPBIT_LISTING",
                        reason=reason,
                    )
                    return True
                return False
            ts = TradeSignal(
                symbol=symbol,
                market="spot",
                side="buy",
                price=price,
                alert_type="UPBIT_LISTING",
                alert_level=AlertLevel.S,
                score=score,
                signal_time=signal_time,
                reason=reason,
            )
            rec = self._h.paper.on_buy_signal(ts, conn)
            if rec and alert_id:
                self._h.db.link_alert_trade(conn, alert_id, rec.order_no)
            if rec:
                self._h.notify.notify_trade(
                    action="open",
                    symbol=symbol,
                    market="spot",
                    side="BUY",
                    price=price,
                    rec=rec,
                    alert_type="UPBIT_LISTING",
                    reason=reason,
                )
                return True
            return False

        ok = await self._h.open_flow.open_futures_intent(
            symbol=symbol,
            side="LONG",
            price=price,
            alert_type="UPBIT_LISTING",
            reason=reason,
            signal_time=signal_time,
            alert_level="S",
            score=100.0,
            alert_id=alert_id,
        )
        return bool(ok)

    async def emit_listing(self, ev) -> None:
        is_fut = str(getattr(ev, "market", "spot") or "spot").lower() in (
            "usdt_m",
            "futures",
            "perp",
        )
        mkt = Market.USDT_M if is_fut else Market.SPOT
        score = ScoreBreakdown(total=100, catalyst=100)
        signal = AlertSignal(
            symbol=ev.symbol,
            market=mkt,
            alert_type=ev.event_type,
            level=AlertLevel.S,
            score=score,
            price=0.0,
            metrics=compute_pump_metrics([], mkt, self._h.config.get("pump", {})),
            signal_time=ev.detected_at,
            message=f"{ev.title}\n{ev.url}",
            signal_source="binance_market",
        )
        if self._h.alert_manager.should_emit(signal):
            attach_venue_to_signal(signal, self._h.exchange_router)
            self._h.state.stats["alerts"] += 1
            bal = self._h.paper.get_balance()
            notify_signal(signal, self._h.config, bal)
            self._h.notify.push_dashboard_event(
                {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
            )
            with self._h.db.session() as conn:
                alert_id = self._h.alert_manager.log_alert(conn, signal, run_id="live")
                if ev.event_type != "LISTING_LIVE":
                    return
                if is_fut:
                    # 先提交告警、释放写锁，open_futures_intent 会用另一个连接记账。
                    conn.commit()
                    # 合约新上线：用合约价开多
                    fprice = self.resolve_binance_price(ev.symbol, market="usdt_m")
                    if fprice > 0:
                        ok = await self._h.open_flow.open_futures_intent(
                            symbol=ev.symbol,
                            side="LONG",
                            price=fprice,
                            alert_type=ev.event_type,
                            reason=f"Binance futures LISTING_LIVE {ev.symbol}",
                            signal_time=ev.detected_at,
                            alert_level="S",
                            score=100.0,
                            alert_id=alert_id,
                        )
                        if not ok:
                            logger.info("Futures LISTING_LIVE open skipped/failed %s", ev.symbol)
                    return
                # 现货开仓已关闭：新上线只保留告警，不再买现货。
                if not getattr(self._h.paper, "enabled", False):
                    logger.info("Spot LISTING_LIVE ignored %s: spot trading disabled", ev.symbol)
                    return
                # 现货新上线：现货价 + 现货 K 线
                price = self.resolve_binance_price(ev.symbol, market="spot")
                if price > 0:
                    ts = TradeSignal(
                        symbol=ev.symbol, market="spot", side="buy", price=price,
                        alert_type=ev.event_type, alert_level=AlertLevel.S,
                        score=score, signal_time=ev.detected_at,
                    )
                    rec = self._h.paper.on_buy_signal(ts, conn)
                    if rec and alert_id:
                        self._h.db.link_alert_trade(conn, alert_id, rec.order_no)
                    if rec:
                        self._h.notify.notify_trade(
                            action="open",
                            symbol=ev.symbol,
                            market="spot",
                            side="BUY",
                            price=price,
                            rec=rec,
                            alert_type=ev.event_type,
                        )

    def resolve_binance_price(self, symbol: str, *, market: str) -> float:
        """现货/合约价格分流：合约用 mark→last→合约K线；现货用 ticker→现货K线。"""
        m = (market or "spot").lower()
        try:
            if m in ("usdt_m", "futures", "perp"):
                try:
                    px = float(self._h.rest.get_futures_mark_price(symbol) or 0)
                    if px > 0:
                        return px
                except Exception:
                    pass
                try:
                    px = float(self._h.rest.get_futures_price(symbol) or 0)
                    if px > 0:
                        return px
                except Exception:
                    pass
                raw = self._h.rest.get_klines(symbol, "1m", limit=1, market="usdt_m")
                return float(raw[-1][4]) if raw else 0.0
            try:
                px = float(self._h.rest.get_spot_price(symbol) or 0)
                if px > 0:
                    return px
            except Exception:
                pass
            raw = self._h.rest.get_klines(symbol, "1m", limit=1, market="spot")
            return float(raw[-1][4]) if raw else 0.0
        except Exception as exc:
            logger.info("Binance price resolve failed %s %s: %s", market, symbol, exc)
            return 0.0

    def fetch_binance_tradable(self, *, want_spot: bool = True, want_futures: bool = True) -> tuple[set[str], set[str]]:
        """现货 / 合约 exchangeInfo 独立拉取，互不影响。"""
        binance = self._h.config.get("binance") or {}
        spot_set: set[str] = set()
        fut_set: set[str] = set()
        with httpx.Client(timeout=15) as client:
            if want_spot:
                try:
                    spot_set = SymbolRegistry.fetch_spot_symbols(
                        client, str(binance.get("spot_base_url") or "https://api.binance.com")
                    )
                except Exception as exc:
                    logger.warning("Binance spot exchangeInfo failed: %s", exc)
            if want_futures:
                try:
                    fut_set = SymbolRegistry.fetch_futures_symbols(
                        client,
                        str(binance.get("futures_base_url") or "https://fapi.binance.com"),
                    )
                except Exception as exc:
                    logger.warning("Binance futures exchangeInfo failed: %s", exc)
        return spot_set, fut_set
