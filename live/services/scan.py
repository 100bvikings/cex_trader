from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

import httpx

from api.serializers import alert_signal_to_dict
from core.alert_intervals import buy_alert_kline_interval, interval_minutes_for
from core.symbol_universe import ordinary_signal_symbol_allowed
from core.market_refresh import attach_market_caps, build_market_snapshot_rows
from core.market_stats import fetch_ath_atl, lookup_market_cap, refresh_market_cap_cache
from core.models import AlertLevel, AlertSignal, Candle, Market, ScoreBreakdown
from core.profit_management import sector_of_symbol
from core.pump_detector import apply_gainer_scan_trigger, compute_pump_metrics, has_pump_trigger
from core.resonance import PendingPump
from core.scalp_reversal import detect_rebound_long
from core.strategy_log import log_strategy_event
from core.trend_context import allow_long
from exchanges.alert_route import attach_venue_to_signal
from notifier.telegram import notify_signal
from runtime.state_store import save_resonance

if TYPE_CHECKING:
    from live.ports import MonitorHost

logger = logging.getLogger("monitor.scan")


class ScanService:
    """行情扫描：WS ticker、涨幅榜、市场快照与清理。"""

    def __init__(self, host: "MonitorHost") -> None:
        self._h = host
        self._last_stock_perp_refresh: datetime | None = None

    async def on_ticker(self, ticker: dict, market: str) -> None:
        self._h.state.stats["tickers"] += 1
        self._h.binance_market_source.note_ticker()
        # 现货 WS 已关闭；若仍收到 spot 推送则直接丢弃
        if market == "spot":
            return
        sym = ticker.get("s", "")
        if not sym.endswith("USDT"):
            return
        price = float(ticker.get("c", 0) or 0)
        try:
            qvol = float(ticker.get("q", 0) or 0)
            if qvol > 0:
                self._h.state.volume_cache[sym] = qvol
        except (TypeError, ValueError):
            qvol = 0.0
        # 普通信号只扫名单内合约。已有持仓的巡检不走这条 ticker 路径。
        if market == "usdt_m" and not ordinary_signal_symbol_allowed(self._h.config, sym):
            return
        # 衰竭开空 / 告警回撤开多：即使未达泵阈值，也跟踪已记录标的价格
        if market == "usdt_m" and price > 0:
            if sym in self._h.state.futures_pump_store:
                await self._h.open_flow.maybe_open_short_exhaustion(sym, price)
            if sym in self._h.state.futures_long_pullback_store:
                await self._h.open_flow.maybe_open_long_pullback(sym, price)

        w = self._h.windows.update_from_ticker(ticker)
        mkt = Market.SPOT if market == "spot" else Market.USDT_M
        pump_cfg = self._h.config.get("pump", {}).get(mkt.value, {})
        th_1m = pump_cfg.get("rolling_1m", {}).get("min_price_change_pct", 3)
        th_5m = pump_cfg.get("rolling_5m", {}).get("min_price_change_pct", 8)
        chg_1m = w.change_pct(60)
        chg_5m = w.change_pct(300)

        # 技术共振多空：有量 + 有波动时节流评估（不要求达到泵阈值）
        if market == "usdt_m" and price > 0:
            await self._h.open_flow.maybe_open_futures_technical(
                sym,
                price,
                quote_volume_24h=qvol or self._h.state.volume_cache.get(sym),
                change_1m_pct=chg_1m,
                change_5m_pct=chg_5m,
            )

        if chg_1m < th_1m and chg_5m < th_5m:
            return

        await self.analyze_symbol(sym, mkt, price, quote_volume_24h=self._h.state.volume_cache.get(sym))

    async def analyze_symbol(
        self,
        symbol: str,
        market: Market,
        price: float,
        *,
        quote_volume_24h: float | None = None,
        change_24h_pct: float | None = None,
        source: str = "ws",
        ) -> None:
        try:
            if market == Market.USDT_M and not ordinary_signal_symbol_allowed(
                self._h.config, symbol
            ):
                logger.debug("Skip analyze %s (%s): not in ordinary signal allowlist", symbol, source)
                return
            liq_reason = self._h._liquidity_skip_reason(symbol, quote_volume_24h)
            if liq_reason and market == Market.SPOT:
                logger.debug("Skip analyze %s (%s): %s", symbol, source, liq_reason)
                return
            interval = buy_alert_kline_interval(self._h.config)
            iv_min = interval_minutes_for(interval)
            raw = self._h.rest.get_klines(symbol, interval, market=market.value, limit=72)
            candles = [Candle.from_kline(k) for k in raw]
            if not candles:
                return
            price = candles[-1].close
            metrics = compute_pump_metrics(candles, market, self._h.config.get("pump", {}), iv_min)
            if quote_volume_24h is not None:
                metrics.quote_volume_24h = quote_volume_24h
            if change_24h_pct is not None:
                metrics.change_24h_pct = change_24h_pct

            if source == "gainer":
                gainer_cfg = self._h.config.get("runtime", {}).get("gainer_scan", {})
                min_chg = float(gainer_cfg.get("min_change_24h_pct", 5.0))
                chg_24h = change_24h_pct if change_24h_pct is not None else metrics.change_24h_pct
                if not apply_gainer_scan_trigger(
                    metrics, change_24h_pct=chg_24h, min_change_24h_pct=min_chg
                ):
                    logger.debug(
                        "Gainer scan skip %s: no pump trigger and 24h %.1f%% < %.1f%%",
                        symbol,
                        chg_24h,
                        min_chg,
                    )
                    return
            elif not has_pump_trigger(metrics):
                return
            alert_type = "PUMP_SPOT" if market == Market.SPOT else "PUMP_USDT_M"
            score = self._h.scoring.score_buy(candles, metrics, market, alert_type=alert_type)
            score.details["kline_interval"] = interval
            score.details["change_1h_pct"] = float(getattr(metrics, "change_1h_pct", 0) or 0)
            # 板块轮动：更新板块热度，热点板块加分
            sec = sector_of_symbol(symbol)
            chg24 = float(metrics.change_24h_pct or 0)
            prev = float(self._h.state.sector_heat.get(sec, chg24))
            self._h.state.sector_heat[sec] = prev * 0.7 + chg24 * 0.3
            rot = (
                self._h.config.get("trading", {})
                .get("profit_management", {})
                .get("sector_rotation", {})
                or {}
            )
            if rot.get("enabled", True):
                ranked = sorted(self._h.state.sector_heat.items(), key=lambda kv: kv[1], reverse=True)
                hot = [
                    k
                    for k, v in ranked[: int(rot.get("top_n_sectors", 2))]
                    if v >= float(rot.get("min_avg_change_pct", 3)) and k != "other"
                ]
                if sec in hot:
                    bonus = float(rot.get("score_bonus", 8))
                    score.total = min(100.0, float(score.total) + bonus)
                    score.details["sector_bonus"] = bonus
                    score.details["hot_sectors"] = hot
                    score.details["size_mult"] = float(rot.get("size_mult", 1.15))
            if market == Market.USDT_M:
                lev_score, _ = self._h.futures_metrics.score_leverage(
                    symbol, self._h.config.get("scoring", {}).get("dimensions", {}).get("chip_leverage", {}).get("usdt_m", {})
                )
                score.chip_leverage = lev_score
            level = AlertLevel(self._h.scoring.level_from_score(score))
            signal_time = datetime.now(timezone.utc)

            pending = PendingPump(symbol, market.value, score.total, price, signal_time, alert_type)
            suppress, merged = self._h.resonance.register(pending)
            with self._h.db.session() as conn:
                save_resonance(self._h.db, conn, self._h.resonance)
            if merged:
                alert_type = "RESONANCE"
                level = AlertLevel(self._h.scoring.level_from_score(
                    ScoreBreakdown(total=merged.score), s_grade=False
                ))
                price = merged.price
                market = Market.SPOT
            elif suppress:
                return

            signal = AlertSignal(
                symbol=symbol, market=market, alert_type=alert_type, level=level,
                score=score, price=price, metrics=metrics, signal_time=signal_time,
                signal_source="binance_market",
            )
            if not self._h.alert_manager.should_emit(signal):
                return
            # 跨所聚合后择优：一条告警绑定一个执行所
            route = attach_venue_to_signal(signal, self._h.exchange_router)
            if route is not None:
                price = float(signal.price)
                logger.info(
                    "Alert venue %s %s → %s @ %s (%s) seen=%s",
                    symbol,
                    alert_type,
                    signal.exchange,
                    price,
                    route.reason,
                    signal.venues_seen,
                )
            self._h.state.stats["alerts"] += 1
            bal = self._h.paper.get_balance()
            notify_signal(signal, self._h.config, bal)
            alert_payload = {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
            self._h.notify.push_dashboard_event(alert_payload)
            with self._h.db.session() as conn:
                alert_id = self._h.alert_manager.log_alert(conn, signal, run_id="live")
                # 开仓记账使用另一条连接。告警写入先提交，避免成交后 database is locked。
                conn.commit()
                await self._h.open_flow.emit_buy_from_alert(
                    conn,
                    symbol=symbol,
                    market=market,
                    alert_type=alert_type,
                    level=level,
                    score=score,
                    price=price,
                    metrics=metrics,
                    signal_time=signal_time,
                    alert_id=alert_id,
                    interval=interval,
                    quote_volume_24h=quote_volume_24h,
                    exchange=signal.exchange,
                )
                await self._h.open_flow.emit_futures_from_alert(
                    conn,
                    symbol=symbol,
                    market=market,
                    alert_type=alert_type,
                    level=level,
                    score=score,
                    price=price,
                    signal_time=signal_time,
                    alert_id=alert_id,
                    exchange=signal.exchange,
                )

        except Exception as exc:
            logger.warning("Analyze %s failed: %s", symbol, exc, exc_info=True)

    async def run_gainer_scan_market(
        self,
        market: Market,
        *,
        top_n: int,
        min_vol: float,
        min_chg: float,
        cooldown_min: float,
        ) -> int:
        """按市场拉 24h 涨幅榜并分析；合约与现货 K 线/阈值互相独立。"""
        try:
            if market == Market.SPOT:
                tickers = await asyncio.to_thread(
                    self._h.rest.get_spot_tickers_24hr, symbol_status="TRADING"
                )
            else:
                tickers = await asyncio.to_thread(self._h.rest.get_futures_tickers_24hr)
        except Exception as exc:
            logger.warning("Gainer scan %s ticker fetch failed: %s", market.value, exc)
            return 0

        candidates: list[tuple[float, str, float]] = []
        for t in tickers:
            sym = str(t.get("symbol", ""))
            if not sym.endswith("USDT"):
                continue
            # 合约侧偶发交割/非永续：仅跟永续常用命名（无下划线）
            if market == Market.USDT_M and "_" in sym:
                continue
            if market == Market.USDT_M and not ordinary_signal_symbol_allowed(
                self._h.config, sym
            ):
                continue
            try:
                chg = float(t.get("priceChangePercent") or 0)
                vol = float(t.get("quoteVolume") or 0)
                price = float(t.get("lastPrice") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0 or vol < min_vol or chg < min_chg:
                continue
            self._h.state.volume_cache[sym] = vol
            candidates.append((chg, sym, vol))

        candidates.sort(reverse=True)
        now = datetime.now(timezone.utc)
        scanned = 0
        key_prefix = f"{market.value}:"
        for chg, sym, vol in candidates[:top_n]:
            cool_key = key_prefix + sym
            last = self._h.state.gainer_scan_ts.get(cool_key)
            if last and (now - last).total_seconds() < cooldown_min * 60:
                continue
            self._h.state.gainer_scan_ts[cool_key] = now
            scanned += 1
            logger.debug(
                "Gainer scan %s: %s +%.1f%% vol=%.1fM",
                market.value,
                sym,
                chg,
                vol / 1e6,
            )
            await self.analyze_symbol(
                sym,
                market,
                0.0,
                quote_volume_24h=vol,
                change_24h_pct=chg,
                source="gainer",
            )
        if scanned:
            logger.info(
                "Gainer scan %s analyzed %d symbols (top %d by 24h change)",
                market.value,
                scanned,
                top_n,
            )
        return scanned

    async def run_gainer_scan_once(self) -> None:
        cfg = self._h.config.get("runtime", {}).get("gainer_scan", {})
        if not cfg.get("enabled", True):
            return
        top_n = int(cfg.get("top_n", 20))
        min_vol = float(cfg.get("min_quote_volume_24h", 5_000_000))
        min_chg = float(cfg.get("min_change_24h_pct", 5.0))
        cooldown_min = float(cfg.get("rescan_cooldown_minutes", 30))
        # 仅币安合约涨幅榜
        fut_cfg = cfg.get("futures") or {}
        if fut_cfg.get("enabled", True):
            await self.run_gainer_scan_market(
                Market.USDT_M,
                top_n=int(fut_cfg.get("top_n", top_n)),
                min_vol=float(fut_cfg.get("min_quote_volume_24h", min_vol)),
                min_chg=float(fut_cfg.get("min_change_24h_pct", min_chg)),
                cooldown_min=float(fut_cfg.get("rescan_cooldown_minutes", cooldown_min)),
            )

    async def gainer_scan_loop(self, stop: asyncio.Event) -> None:
        cfg = self._h.config.get("runtime", {}).get("gainer_scan", {})
        if not cfg.get("enabled", True):
            return
        interval = float(cfg.get("interval_seconds", 900))
        logger.info(
            "24h gainer scan started (binance futures only, every %.0fs, top %s, min vol %.1fM)",
            interval,
            cfg.get("top_n", 20),
            float(cfg.get("min_quote_volume_24h", 5_000_000)) / 1e6,
        )
        while not stop.is_set():
            try:
                await self.run_gainer_scan_once()
            except Exception as exc:
                logger.warning("Gainer scan error: %s", exc)
            interval = float(self._h.config.get("runtime", {}).get("gainer_scan", {}).get("interval_seconds", 900))
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def market_quotes_refresh_loop(self, stop: asyncio.Event) -> None:
        """币安 USDT-M 行情定时落库（REST 24h + 合约 WS 滚动窗口）。"""
        interval = float(self._h.config.get("runtime", {}).get("market_quotes_refresh_seconds", 15))
        logger.info("Market quotes refresh started (every %.0fs, binance futures only)", interval)
        try:
            n = await self.refresh_market_quotes_once()
            logger.info("Initial market quotes refresh: %d symbols", n)
            await self.snapshot_venue_equity_once()
        except Exception as exc:
            logger.warning("Initial market quotes refresh failed: %s", exc)
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                pass
            try:
                n = await self.refresh_market_quotes_once()
                logger.debug("Market quotes refreshed: %d symbols", n)
                await self.snapshot_venue_equity_once()
            except Exception as exc:
                logger.warning("Market quotes refresh error: %s", exc)
            interval = float(self._h.config.get("runtime", {}).get("market_quotes_refresh_seconds", 15))

    def _maybe_refresh_stock_perps(self) -> None:
        """周期性从 exchangeInfo 刷新 TradFi 股票永续集合。"""
        from core.tradfi_stocks import refresh_stock_perp_symbols_from_rest, stock_perps_cfg

        cfg = stock_perps_cfg(self._h.config)
        interval = float(cfg.get("refresh_seconds", 3600) or 3600)
        now = datetime.now(timezone.utc)
        last = self._last_stock_perp_refresh
        if last and (now - last).total_seconds() < interval:
            return
        try:
            refresh_stock_perp_symbols_from_rest(self._h.rest, self._h.config)
            self._last_stock_perp_refresh = now
        except Exception as exc:
            logger.debug("stock perps refresh skipped: %s", exc)

    async def refresh_market_quotes_once(self) -> int:
        """仅刷新币安 USDT-M 行情快照；现货 / OKX / Bitget 已停用。"""
        self._maybe_refresh_stock_perps()
        tickers = await asyncio.to_thread(self._h.rest.get_futures_tickers_24hr)
        exclude = set(
            (self._h.config.get("filters") or {}).get("usdt_m", {}).get("exclude_symbols")
            or []
        )
        if exclude:
            tickers = [t for t in tickers if str(t.get("symbol", "")) not in exclude]
        caps = await asyncio.to_thread(refresh_market_cap_cache)
        now = datetime.now(timezone.utc)
        for t in tickers:
            sym = str(t.get("symbol", ""))
            if sym.endswith("USDT"):
                try:
                    self._h.state.volume_cache[sym] = float(t.get("quoteVolume") or 0)
                except (TypeError, ValueError):
                    pass
        trading_symbols = {
            str(t.get("symbol", ""))
            for t in tickers
            if str(t.get("symbol", "")).endswith("USDT")
        }
        rows = build_market_snapshot_rows(
            tickers,
            self._h.windows,
            updated_at=now,
            market="usdt_m",
            trading_symbols=trading_symbols,
        )
        for r in rows:
            r["exchange"] = "binance"
        attach_market_caps(rows, caps)
        total = 0
        with self._h.db.session() as conn:
            n = self._h.db.bulk_upsert_market_snapshots(conn, rows)
            total += n
            removed = self._h.db.delete_market_snapshots_not_in(
                conn, trading_symbols, market="usdt_m", exchange="binance"
            )
            if removed:
                logger.info("Purged %d non-trading binance futures snapshots", removed)
            # 清掉历史现货 / 多所快照，避免行情页串数据
            purged_spot = conn.execute(
                "DELETE FROM market_snapshots WHERE LOWER(COALESCE(market,''))='spot'"
            ).rowcount
            purged_venues = conn.execute(
                "DELETE FROM market_snapshots WHERE LOWER(COALESCE(exchange,'')) IN ('okx','bitget')"
            ).rowcount
            if purged_spot or purged_venues:
                logger.info(
                    "Purged legacy snapshots spot=%s okx/bitget=%s",
                    purged_spot,
                    purged_venues,
                )
        return total

    async def refresh_venue_market_quotes_once(self, venue: str) -> int:
        """已停用：仅币安合约行情。"""
        return 0

    async def snapshot_venue_equity_once(self) -> None:
        """各所权益写入 account_snapshots，供资金曲线按所隔离。"""
        from exchanges.registry import fetch_venue_accounts

        now = datetime.now(timezone.utc)
        try:
            accounts = await asyncio.to_thread(fetch_venue_accounts, self._h.config)
        except Exception as exc:
            logger.debug("venue equity snapshot failed: %s", exc)
            return
        for row in accounts:
            vid = str(row.get("id") or row.get("exchange") or "").lower()
            if not vid:
                continue
            if not row.get("connected"):
                continue
            equity = float(row.get("futures_usdt") or row.get("equity_usdt") or 0)
            with self._h.db.session() as conn:
                self._h.db.insert_account_snapshot(
                    conn,
                    timestamp=now,
                    balance_usdt=equity,
                    event="venue_equity",
                    run_id="live",
                    wallet="usdt_m",
                    exchange=vid,
                )

    async def market_stats_loop(self, stop: asyncio.Event) -> None:
        interval = float(self._h.config.get("runtime", {}).get("market_stats_seconds", 600))
        logger.info("Market stats enricher started (every %.0fs)", interval)
        while not stop.is_set():
            try:
                await self.enrich_market_stats_once()
            except Exception as exc:
                logger.warning("Market stats enricher error: %s", exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def enrich_market_stats_once(self) -> None:
        caps = await asyncio.to_thread(refresh_market_cap_cache)
        top_n = int(self._h.config.get("runtime", {}).get("market_stats_top_symbols", 150))
        with self._h.db.session() as conn:
            symbols = self._h.db.list_market_snapshots_for_stats(
                conn, market="usdt_m", limit=top_n, exchange="binance"
            )
        if not symbols:
            return
        now = datetime.now(timezone.utc)
        for sym in symbols:
            ath, atl = await asyncio.to_thread(fetch_ath_atl, self._h.rest, sym, market="usdt_m")
            cap = lookup_market_cap(sym, caps)
            with self._h.db.session() as conn:
                self._h.db.update_market_stats(
                    conn,
                    symbol=sym,
                    market="usdt_m",
                    market_cap_usdt=cap,
                    ath_price=ath,
                    atl_price=atl,
                    stats_updated_at=now,
                    exchange="binance",
                )
            await asyncio.sleep(0.08)

    async def daily_report_loop(self, stop: asyncio.Event) -> None:
        """北京时间 0 点生成上一日盈亏报表。"""
        from datetime import timedelta

        from analysis.daily_report import (
            REPORT_EXCHANGES,
            generate_and_save_daily_reports_all_venues,
            yesterday_shanghai,
        )
        from core.timezone_util import now_shanghai

        async def _catch_up_yesterday() -> None:
            yday = yesterday_shanghai()
            with self._h.db.session() as conn:
                if all(
                    self._h.db.has_daily_report(conn, yday, exchange=ex)
                    for ex in REPORT_EXCHANGES
                ):
                    return
            try:
                generate_and_save_daily_reports_all_venues(self._h.db, yday)
                logger.info("Daily PnL report catch-up generated for %s (all venues)", yday)
            except Exception as exc:
                logger.warning("Daily report catch-up failed: %s", exc)

        await _catch_up_yesterday()
        logger.info("Daily report scheduler started (Asia/Shanghai midnight)")

        while not stop.is_set():
            now = now_shanghai()
            next_run = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
            wait_seconds = max((next_run - now).total_seconds(), 1.0)
            try:
                await asyncio.wait_for(stop.wait(), timeout=wait_seconds)
                break
            except asyncio.TimeoutError:
                pass
            yday = yesterday_shanghai()
            try:
                generate_and_save_daily_reports_all_venues(self._h.db, yday)
                logger.info("Daily PnL report generated for %s", yday)
            except Exception as exc:
                logger.warning("Daily report generation failed: %s", exc)

    async def stale_cleanup_loop(self, stop: asyncio.Event) -> None:
        """北京时间 00:05 清理低效持仓槽位。"""
        from datetime import timedelta

        from core.stale_position import load_stale_cleanup_config
        from core.timezone_util import SHANGHAI, now_shanghai

        cfg = load_stale_cleanup_config(self._h.config)
        if not cfg.enabled:
            logger.info("Stale position cleanup disabled")
            return

        logger.info(
            "Stale cleanup scheduler started (Asia/Shanghai %02d:%02d, open>=%d -> <=%d)",
            cfg.shanghai_hour,
            cfg.shanghai_minute,
            cfg.trigger_min_open,
            cfg.target_max_open,
        )

        while not stop.is_set():
            now = now_shanghai()
            next_local = now.replace(
                hour=cfg.shanghai_hour,
                minute=cfg.shanghai_minute,
                second=0,
                microsecond=0,
            )
            if now >= next_local:
                next_local += timedelta(days=1)
            wait_seconds = max((next_local - now).total_seconds(), 1.0)
            try:
                await asyncio.wait_for(stop.wait(), timeout=wait_seconds)
                break
            except asyncio.TimeoutError:
                pass
            cleanup_at = datetime.now(timezone.utc)
            try:
                with self._h.db.session() as conn:
                    records = self._h.paper.run_stale_cleanup(
                        conn, cleanup_at, self._h.rest, self._h.config
                    )
                if records:
                    logger.info(
                        "Stale cleanup closed %d position(s) at %s",
                        len(records),
                        cleanup_at.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M %Z"),
                    )
                    for rec in records:
                        self._h.notify.notify_trade(
                            action="close",
                            symbol=rec.symbol,
                            market="spot",
                            side="SELL",
                            price=rec.price,
                            rec=rec,
                            alert_type="STALE_CLEANUP",
                        )
            except Exception as exc:
                logger.warning("Stale cleanup failed: %s", exc)

    async def config_watch_loop(self, stop: asyncio.Event) -> None:
        """监听 config.yaml 本地变更并热加载。"""
        logger.info("Config file watch started: %s", self._h.config_path)
        while not stop.is_set():
            await asyncio.sleep(2)
            try:
                self._h.config_manager.reload_if_changed()
            except Exception as exc:
                logger.warning("Config watch error: %s", exc)
