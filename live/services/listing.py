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
                if events:
                    by_notice: dict[str, list[UpbitListingEvent]] = {}
                    for ev in events:
                        by_notice.setdefault(ev.notice_id, []).append(ev)
                    for notice_id, notice_events in by_notice.items():
                        try:
                            await self.emit_upbit_notice(notice_events)
                        except Exception:
                            self._h.upbit.release_pending([notice_id])
                            raise
                        self._h.upbit.mark_emitted([notice_id])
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
                if events:
                    by_notice: dict[str, list[UpbitListingEvent]] = {}
                    for ev in events:
                        by_notice.setdefault(ev.notice_id, []).append(ev)
                    for notice_id, notice_events in by_notice.items():
                        try:
                            await self.emit_upbit_notice(notice_events)
                        except Exception:
                            self._h.upbit_x.release_pending([notice_id])
                            raise
                        self._h.upbit_x.mark_emitted([notice_id])
                self._h.upbit_listing_source.note_social_ok()
            except Exception as exc:
                self._h.upbit_listing_source.note_social_error(str(exc))
                logger.warning("Upbit X listing poll error: %s", exc)
            await asyncio.sleep(max(interval, 5.0))

    async def emit_upbit_notice(self, events: list[UpbitListingEvent]) -> None:
        """同一 notice：TG 推一次；多所择优/回退开仓（币安没有则 OKX/Bitget）。"""
        if not events:
            return
        self._h._sync_upbit_source_flags()
        cfg = self._h.config.get("upbit") or {}
        # 现货已全局关闭；是否强制开合约以信号源 force_open 为准（同步 upbit.open_futures）
        open_spot = False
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

        if bool(cfg.get("telegram_alert", True)):
            send_telegram(
                format_upbit_telegram(
                    title=head.title,
                    url=head.url,
                    rows=rows,
                    venue_lines=venue_lines,
                ),
                self._h.config,
            )

        score = ScoreBreakdown(total=100, catalyst=100)
        with self._h.db.session() as conn:
            for ev, (symbol, on_spot, on_fut) in zip(events, rows):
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
                self._h.state.stats["alerts"] += 1
                self._h.alert_manager.should_emit(signal)
                attach_venue_to_signal(signal, self._h.exchange_router)
                bal = self._h.paper.get_balance()
                self._h.notify.push_dashboard_event(
                    {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
                )
                alert_id = self._h.alert_manager.log_alert(conn, signal, run_id="live")

                opened_any = False
                if open_spot:
                    opened_any = (
                        await self.upbit_open_routed(
                            conn,
                            base=ev.base,
                            market=XMarketKind.SPOT,
                            score=score,
                            signal_time=ev.detected_at,
                            alert_id=alert_id,
                            title=ev.title,
                        )
                        or opened_any
                    )
                if open_fut:
                    opened_any = (
                        await self.upbit_open_routed(
                            conn,
                            base=ev.base,
                            market=XMarketKind.USDT_M,
                            score=score,
                            signal_time=ev.detected_at,
                            alert_id=alert_id,
                            title=ev.title,
                        )
                        or opened_any
                    )
                if not opened_any:
                    logger.info(
                        "Upbit listing %s: no venue available/open failed (%s)",
                        symbol,
                        ev.title[:80],
                    )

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
