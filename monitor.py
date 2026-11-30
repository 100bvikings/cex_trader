#!/usr/bin/env python3
"""Live 监控主程序 — Spot + USDT-M WebSocket。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.db import Database
from binance.futures_metrics import FuturesMetricsClient
from binance.rest_client import BinanceRestClient
from binance.ws_client import BinanceWSClient
from core.aggressive import apply_aggressive_mode
from core.alert_manager import AlertManager
from core.config import load_config
from core.config_manager import ConfigManager
from core.listing_detector import ListingDetector
from core.market_refresh import attach_market_caps, build_spot_snapshot_rows
from core.market_stats import fetch_ath_atl, lookup_market_cap, refresh_market_cap_cache
from core.models import AlertLevel, AlertSignal, Candle, Market, ScoreBreakdown
from core.position_patrol import PatrolHit, evaluate_open_positions
from core.pump_detector import compute_pump_metrics, apply_gainer_scan_trigger, has_pump_trigger
from core.alert_intervals import (
    buy_alert_kline_interval,
    interval_minutes_for,
    sell_alert_kline_interval,
    sell_patrol_kline_intervals,
)
from core.resonance import PendingPump, ResonanceTracker
from core.rolling_window import RollingWindowStore
from core.scoring.engine import ScoringEngine
from core.sell_detector import SellDetector
from core.symbol_registry import SymbolRegistry
from notifier.telegram import notify_signal
from onchain.provider import create_onchain_provider
from api.app import create_app, set_monitor
from api.serializers import alert_signal_to_dict
from runtime.event_bus import bus
from runtime.event_forwarder import forward_event
from runtime.health_server import run_health_server
from runtime.persistence import GracefulShutdown
from runtime.state_store import (
    load_monitor_stats,
    load_resonance,
    save_monitor_stats,
    save_resonance,
)
from trading.models import TradeSignal
from trading.futures_paper import PaperFuturesExecutor
from trading.paper import PaperTradingExecutor
from trading.wallets import DualWalletLedger

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler("logs/monitor.log"), logging.StreamHandler()],
)
logger = logging.getLogger("monitor")


class LiveMonitor:
    def __init__(self, config: dict, *, aggressive: bool = False, config_path: str | Path = "config.yaml") -> None:
        self.config_path = Path(config_path)
        self.aggressive = aggressive
        self.config_manager = ConfigManager(self.config_path, aggressive_cli=aggressive)
        self.config_manager.add_listener(self.apply_config)
        self.config = config
        bcfg = config["binance"]
        self.rest = BinanceRestClient(
            bcfg["spot_base_url"], bcfg["futures_base_url"], bcfg.get("request_delay", 0.05)
        )
        self.futures_metrics = FuturesMetricsClient(bcfg["futures_base_url"])
        self.db = Database(config.get("runtime", {}).get("db_path", "data/trades.db"))
        self.scoring = ScoringEngine(config)
        self.scoring.set_pump_config(config.get("pump", {}))
        self.sell_detector = SellDetector(config, self.scoring, aggressive=aggressive)
        self.alert_manager = AlertManager(config, self.db)
        paper_cfg = config.get("trading", {}).get("paper", {})
        fut_cfg = config.get("trading", {}).get("futures_paper", {})
        self.wallets = DualWalletLedger(
            self.db,
            run_id="live",
            spot_initial=float(paper_cfg.get("initial_balance_usdt", 100000)),
            futures_initial=float(fut_cfg.get("initial_balance_usdt", 0)),
        )
        self.paper = PaperTradingExecutor(
            config, self.db, run_id="live", wallets=self.wallets
        )
        self.futures_paper = PaperFuturesExecutor(
            config, self.db, self.wallets, run_id="live"
        )
        self.registry = SymbolRegistry()
        self.listing = ListingDetector(config)
        self.windows = RollingWindowStore()
        self.resonance = ResonanceTracker.from_config(config)
        self.onchain = create_onchain_provider(config)
        self._hot_symbols: set[str] = set()
        self._volume_cache: dict[str, float] = {}
        self._gainer_scan_ts: dict[str, datetime] = {}
        self._symbol_pump_alerts: dict[str, dict] = {}
        self._stats = {"tickers": 0, "alerts": 0, "started": datetime.now(timezone.utc).isoformat()}
        self._restore_runtime_state()

    def _push_dashboard_event(self, payload: dict) -> None:
        asyncio.create_task(bus.publish(payload))
        forward_event(self.config, payload)

    def _restore_runtime_state(self) -> None:
        with self.db.session() as conn:
            stats = load_monitor_stats(self.db, conn)
            if stats:
                self._stats.update({k: stats[k] for k in ("tickers", "alerts") if k in stats})
            load_resonance(self.db, conn, self.resonance)

    def _persist_runtime_state(self) -> None:
        with self.db.session() as conn:
            save_resonance(self.db, conn, self.resonance)
            save_monitor_stats(self.db, conn, self._stats)

    def apply_config(self, config: dict) -> None:
        """热加载：更新内存中的策略配置，不中断 WebSocket。"""
        self.config = config
        self.scoring = ScoringEngine(config)
        self.scoring.set_pump_config(config.get("pump", {}))
        self.sell_detector = SellDetector(config, self.scoring, aggressive=self.aggressive)
        self.alert_manager.update_from_config(config)
        self.paper.reload_config(config)
        self.futures_paper.reload_config(config)
        rc = config.get("alerts", {}).get("resonance", {})
        self.resonance.window_seconds = rc.get("window_seconds", self.resonance.window_seconds)
        self.resonance.bonus_score = rc.get("bonus_score", self.resonance.bonus_score)
        self.resonance.min_score_each_side = rc.get("min_score_each_side", self.resonance.min_score_each_side)
        self.resonance.suppress_individual = rc.get("suppress_individual", self.resonance.suppress_individual)
        self.listing.cfg = config.get("listing", {})
        self.listing.keywords_en = self.listing.cfg.get("keywords", {}).get("en", [])
        self.listing.keywords_zh = self.listing.cfg.get("keywords", {}).get("zh", [])
        logger.info("Config hot-reloaded")

    def _spot_volume_filter(self) -> dict:
        return self.config.get("filters", {}).get("spot", {})

    def _passes_liquidity(self, symbol: str, quote_volume_24h: float | None = None) -> bool:
        filt = self._spot_volume_filter()
        if not filt.get("volume_filter_enabled", False):
            return True
        min_vol = float(filt.get("min_quote_volume_24h", 1_000_000))
        vol = quote_volume_24h if quote_volume_24h is not None else self._volume_cache.get(symbol)
        if vol is None:
            return True
        return vol >= min_vol

    def _liquidity_skip_reason(self, symbol: str, quote_volume_24h: float | None = None) -> str | None:
        if self._passes_liquidity(symbol, quote_volume_24h):
            return None
        vol = quote_volume_24h or self._volume_cache.get(symbol, 0)
        min_vol = float(self._spot_volume_filter().get("min_quote_volume_24h", 1_000_000))
        return f"low liquidity ({vol/1e6:.2f}M < {min_vol/1e6:.1f}M 24h vol)"

    def _prior_alert_context(self, symbol: str, signal_time: datetime) -> tuple[float | None, float | None]:
        prior = self._symbol_pump_alerts.get(symbol)
        if not prior:
            return None, None
        prior_time = prior.get("time")
        if not isinstance(prior_time, datetime):
            return None, None
        if prior_time.tzinfo is None:
            prior_time = prior_time.replace(tzinfo=timezone.utc)
        hours = (signal_time - prior_time).total_seconds() / 3600.0
        return prior.get("chg_4h"), hours

    def _record_pump_alert(self, symbol: str, signal_time: datetime, metrics) -> None:
        if metrics is None:
            return
        self._symbol_pump_alerts[symbol] = {
            "time": signal_time,
            "chg_4h": float(getattr(metrics, "change_4h_pct", 0) or 0),
        }

    async def _emit_buy_from_alert(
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
    ) -> None:
        if market != Market.SPOT or alert_type not in ("PUMP_SPOT", "RESONANCE", "LISTING_LIVE"):
            return
        prior_chg, prior_hours = self._prior_alert_context(symbol, signal_time)
        ts = TradeSignal(
            symbol=symbol,
            market="spot",
            side="buy",
            price=price,
            alert_type=alert_type,
            alert_level=level,
            score=score,
            signal_time=signal_time,
            metrics=metrics,
            quote_volume_24h=quote_volume_24h,
            prior_alert_chg_4h=prior_chg,
            prior_alert_hours_ago=prior_hours,
        )
        rec = self.paper.on_buy_signal(ts, conn)
        self._record_pump_alert(symbol, signal_time, metrics)
        if rec:
            if alert_id:
                self.db.link_alert_trade(conn, alert_id, rec.order_no)
            logger.info(
                "Paper BUY %s @ %s $%s [%s] (alert %s)",
                symbol,
                price,
                rec.cost_usdt,
                rec.order_no,
                interval,
            )

    def health(self) -> dict:
        return {
            "status": "ok",
            "tickers_processed": self._stats["tickers"],
            "alerts": self._stats["alerts"],
            "started": self._stats["started"],
            "balance": self.paper.get_balance(),
            "config_last_reload": self.config_manager.last_reload_at,
            "aggressive_mode": self.aggressive,
        }

    async def poll_listings(self) -> None:
        while True:
            interval = self.config.get("listing", {}).get("poll_interval_seconds", 180)
            try:
                with httpx.Client(timeout=15) as client:
                    spot = SymbolRegistry.fetch_spot_symbols(client, self.config["binance"]["spot_base_url"])
                new_syms = self.registry.diff("spot", spot)
                for sym in new_syms:
                    ev = self.listing.check_new_trading(sym, "spot")
                    await self._emit_listing(ev)
                for ev in self.listing.poll_announcements(spot):
                    await self._emit_listing(ev)
            except Exception as exc:
                logger.warning("Listing poll error: %s", exc)
            await asyncio.sleep(interval)

    async def _emit_listing(self, ev) -> None:
        score = ScoreBreakdown(total=100, catalyst=100)
        signal = AlertSignal(
            symbol=ev.symbol,
            market=Market.SPOT,
            alert_type=ev.event_type,
            level=AlertLevel.S,
            score=score,
            price=0.0,
            metrics=compute_pump_metrics([], Market.SPOT, self.config.get("pump", {})),
            signal_time=ev.detected_at,
            message=f"{ev.title}\n{ev.url}",
        )
        if self.alert_manager.should_emit(signal):
            self._stats["alerts"] += 1
            bal = self.paper.get_balance()
            notify_signal(signal, self.config, bal)
            self._push_dashboard_event(
                {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
            )
            with self.db.session() as conn:
                alert_id = self.alert_manager.log_alert(conn, signal, run_id="live")
                if ev.event_type == "LISTING_LIVE":
                    # 需要价格：拉一根 K 线
                    try:
                        raw = self.rest.get_klines(ev.symbol, "5m", limit=1)
                        price = float(raw[-1][4]) if raw else 0.0
                    except Exception:
                        price = 0.0
                    if price > 0:
                        ts = TradeSignal(
                            symbol=ev.symbol, market="spot", side="buy", price=price,
                            alert_type=ev.event_type, alert_level=AlertLevel.S,
                            score=score, signal_time=ev.detected_at,
                        )
                        rec = self.paper.on_buy_signal(ts, conn)
                        if rec and alert_id:
                            self.db.link_alert_trade(conn, alert_id, rec.order_no)

    async def on_ticker(self, ticker: dict, market: str) -> None:
        self._stats["tickers"] += 1
        sym = ticker.get("s", "")
        if not sym.endswith("USDT"):
            return
        w = self.windows.update_from_ticker(ticker)
        mkt = Market.SPOT if market == "spot" else Market.USDT_M
        pump_cfg = self.config.get("pump", {}).get(mkt.value, {})
        th_1m = pump_cfg.get("rolling_1m", {}).get("min_price_change_pct", 3)
        th_5m = pump_cfg.get("rolling_5m", {}).get("min_price_change_pct", 8)
        chg_1m = w.change_pct(60)
        chg_5m = w.change_pct(300)
        if chg_1m < th_1m and chg_5m < th_5m:
            return

        try:
            qvol = float(ticker.get("q", 0) or 0)
            if qvol > 0:
                self._volume_cache[sym] = qvol
        except (TypeError, ValueError):
            pass

        await self._analyze_symbol(sym, mkt, float(ticker.get("c", 0)), quote_volume_24h=self._volume_cache.get(sym))

    async def _analyze_symbol(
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
            liq_reason = self._liquidity_skip_reason(symbol, quote_volume_24h)
            if liq_reason and market == Market.SPOT:
                logger.debug("Skip analyze %s (%s): %s", symbol, source, liq_reason)
                return
            interval = buy_alert_kline_interval(self.config)
            iv_min = interval_minutes_for(interval)
            raw = self.rest.get_klines(symbol, interval, market=market.value, limit=72)
            candles = [Candle.from_kline(k) for k in raw]
            if not candles:
                return
            price = candles[-1].close
            metrics = compute_pump_metrics(candles, market, self.config.get("pump", {}), iv_min)
            if quote_volume_24h is not None:
                metrics.quote_volume_24h = quote_volume_24h
            if change_24h_pct is not None:
                metrics.change_24h_pct = change_24h_pct

            if source == "gainer":
                gainer_cfg = self.config.get("runtime", {}).get("gainer_scan", {})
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
            score = self.scoring.score_buy(candles, metrics, market, alert_type=alert_type)
            score.details["kline_interval"] = interval
            if market == Market.USDT_M:
                lev_score, _ = self.futures_metrics.score_leverage(
                    symbol, self.config.get("scoring", {}).get("dimensions", {}).get("chip_leverage", {}).get("usdt_m", {})
                )
                score.chip_leverage = lev_score
            level = AlertLevel(self.scoring.level_from_score(score))
            signal_time = datetime.now(timezone.utc)

            pending = PendingPump(symbol, market.value, score.total, price, signal_time, alert_type)
            suppress, merged = self.resonance.register(pending)
            with self.db.session() as conn:
                save_resonance(self.db, conn, self.resonance)
            if merged:
                alert_type = "RESONANCE"
                level = AlertLevel(self.scoring.level_from_score(
                    ScoreBreakdown(total=merged.score), s_grade=False
                ))
                price = merged.price
                market = Market.SPOT
            elif suppress:
                return

            signal = AlertSignal(
                symbol=symbol, market=market, alert_type=alert_type, level=level,
                score=score, price=price, metrics=metrics, signal_time=signal_time,
            )
            if not self.alert_manager.should_emit(signal):
                return
            self._stats["alerts"] += 1
            bal = self.paper.get_balance()
            notify_signal(signal, self.config, bal)
            alert_payload = {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
            self._push_dashboard_event(alert_payload)
            with self.db.session() as conn:
                alert_id = self.alert_manager.log_alert(conn, signal, run_id="live")
                await self._emit_buy_from_alert(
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
                )

        except Exception as exc:
            logger.debug("Analyze %s failed: %s", symbol, exc)

    async def _emit_sell_alert(self, hit: PatrolHit) -> None:
        """卖出告警 → 记录 / 推送 / 模拟盘平仓（与买入告警触发买入对称）。"""
        sell = hit.sell
        pos = hit.position
        iv_min = interval_minutes_for(hit.kline_interval)
        metrics = compute_pump_metrics(
            hit.candles, Market.SPOT, self.config.get("pump", {}), iv_min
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
        )
        if not self.alert_manager.should_emit(signal):
            return

        self._stats["alerts"] += 1
        bal = self.paper.get_balance()
        notify_signal(signal, self.config, bal)
        alert_payload = {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
        self._push_dashboard_event(alert_payload)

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
        with self.db.session() as conn:
            alert_id = self.alert_manager.log_alert(conn, signal, run_id="live")
            rec = self.paper.on_sell_signal(ts, pos["id"], conn)
            if rec:
                if alert_id:
                    self.db.link_alert_trade(conn, alert_id, rec.order_no)
                logger.info(
                    "Paper SELL %s @ %s pnl=%+.1f%% [%s] (%s)",
                    sell.symbol,
                    sell.price,
                    rec.pnl_pct or 0,
                    rec.order_no,
                    sell.alert_type,
                )
                self._push_dashboard_event(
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

    async def _run_position_patrol(self) -> None:
        positions = self.paper.get_open_positions()
        if not positions:
            return
        patrol_intervals = sell_patrol_kline_intervals(self.config)
        hits = evaluate_open_positions(
            positions=list(positions),
            rest=self.rest,
            sell_detector=self.sell_detector,
            paper=self.paper,
            db=self.db,
            patrol_kline_interval=patrol_intervals[0],
            patrol_kline_intervals=patrol_intervals,
        )
        for hit in hits:
            await self._emit_sell_alert(hit)

    async def position_patrol_loop(self, stop: asyncio.Event) -> None:
        runtime = self.config.get("runtime", {})
        interval = float(runtime.get("position_patrol_seconds", 60))
        patrol_list = sell_patrol_kline_intervals(self.config)
        logger.info(
            "Position patrol started (every %.0fs, sell alert klines %s)",
            interval,
            "+".join(patrol_list),
        )
        while not stop.is_set():
            try:
                await self._run_position_patrol()
            except Exception as exc:
                logger.warning("Position patrol loop error: %s", exc)
            interval = float(self.config.get("runtime", {}).get("position_patrol_seconds", 60))
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def config_watch_loop(self, stop: asyncio.Event) -> None:
        """监听 config.yaml 本地变更并热加载。"""
        logger.info("Config file watch started: %s", self.config_path)
        while not stop.is_set():
            await asyncio.sleep(2)
            try:
                self.config_manager.reload_if_changed()
            except Exception as exc:
                logger.warning("Config watch error: %s", exc)

    async def _refresh_market_quotes_once(self) -> int:
        tickers = await asyncio.to_thread(self.rest.get_spot_tickers_24hr, symbol_status="TRADING")
        exclude = set(self._spot_volume_filter().get("exclude_symbols") or [])
        if exclude:
            tickers = [t for t in tickers if str(t.get("symbol", "")) not in exclude]
        caps = await asyncio.to_thread(refresh_market_cap_cache)
        now = datetime.now(timezone.utc)
        for t in tickers:
            sym = str(t.get("symbol", ""))
            if sym.endswith("USDT"):
                try:
                    self._volume_cache[sym] = float(t.get("quoteVolume") or 0)
                except (TypeError, ValueError):
                    pass
        trading_symbols = {
            str(t.get("symbol", ""))
            for t in tickers
            if str(t.get("symbol", "")).endswith("USDT")
        }
        rows = build_spot_snapshot_rows(
            tickers,
            self.windows,
            updated_at=now,
            trading_symbols=trading_symbols,
        )
        attach_market_caps(rows, caps)
        with self.db.session() as conn:
            n = self.db.bulk_upsert_market_snapshots(conn, rows)
            removed = self.db.delete_market_snapshots_not_in(conn, trading_symbols, market="spot")
            if removed:
                logger.info("Purged %d non-trading market snapshots", removed)
        return n

    async def _run_gainer_scan_once(self) -> None:
        cfg = self.config.get("runtime", {}).get("gainer_scan", {})
        if not cfg.get("enabled", True):
            return
        top_n = int(cfg.get("top_n", 20))
        min_vol = float(cfg.get("min_quote_volume_24h", 5_000_000))
        min_chg = float(cfg.get("min_change_24h_pct", 5.0))
        cooldown_min = float(cfg.get("rescan_cooldown_minutes", 30))

        try:
            tickers = await asyncio.to_thread(self.rest.get_spot_tickers_24hr, symbol_status="TRADING")
        except Exception as exc:
            logger.warning("Gainer scan ticker fetch failed: %s", exc)
            return

        candidates: list[tuple[float, str, float]] = []
        for t in tickers:
            sym = str(t.get("symbol", ""))
            if not sym.endswith("USDT"):
                continue
            try:
                chg = float(t.get("priceChangePercent") or 0)
                vol = float(t.get("quoteVolume") or 0)
                price = float(t.get("lastPrice") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0 or vol < min_vol or chg < min_chg:
                continue
            self._volume_cache[sym] = vol
            candidates.append((chg, sym, vol))

        candidates.sort(reverse=True)
        now = datetime.now(timezone.utc)
        scanned = 0
        for chg, sym, vol in candidates[:top_n]:
            last = self._gainer_scan_ts.get(sym)
            if last and (now - last).total_seconds() < cooldown_min * 60:
                continue
            self._gainer_scan_ts[sym] = now
            scanned += 1
            logger.debug("Gainer scan: %s +%.1f%% vol=%.1fM", sym, chg, vol / 1e6)
            await self._analyze_symbol(
                sym,
                Market.SPOT,
                0.0,
                quote_volume_24h=vol,
                change_24h_pct=chg,
                source="gainer",
            )
        if scanned:
            logger.info("Gainer scan analyzed %d symbols (top %d by 24h change)", scanned, top_n)

    async def gainer_scan_loop(self, stop: asyncio.Event) -> None:
        cfg = self.config.get("runtime", {}).get("gainer_scan", {})
        if not cfg.get("enabled", True):
            return
        interval = float(cfg.get("interval_seconds", 900))
        logger.info(
            "24h gainer scan started (every %.0fs, top %s, min vol %.1fM)",
            interval,
            cfg.get("top_n", 20),
            float(cfg.get("min_quote_volume_24h", 5_000_000)) / 1e6,
        )
        while not stop.is_set():
            try:
                await self._run_gainer_scan_once()
            except Exception as exc:
                logger.warning("Gainer scan error: %s", exc)
            interval = float(self.config.get("runtime", {}).get("gainer_scan", {}).get("interval_seconds", 900))
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def market_quotes_refresh_loop(self, stop: asyncio.Event) -> None:
        """全市场 Spot 行情定时落库（REST 24h + WS 滚动窗口短周期涨幅）。"""
        interval = float(self.config.get("runtime", {}).get("market_quotes_refresh_seconds", 15))
        logger.info("Market quotes refresh started (every %.0fs, full spot universe)", interval)
        try:
            n = await self._refresh_market_quotes_once()
            logger.info("Initial market quotes refresh: %d symbols", n)
        except Exception as exc:
            logger.warning("Initial market quotes refresh failed: %s", exc)
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                pass
            try:
                n = await self._refresh_market_quotes_once()
                logger.debug("Market quotes refreshed: %d symbols", n)
            except Exception as exc:
                logger.warning("Market quotes refresh error: %s", exc)
            interval = float(self.config.get("runtime", {}).get("market_quotes_refresh_seconds", 15))

    async def _enrich_market_stats_once(self) -> None:
        caps = await asyncio.to_thread(refresh_market_cap_cache)
        top_n = int(self.config.get("runtime", {}).get("market_stats_top_symbols", 150))
        with self.db.session() as conn:
            symbols = self.db.list_market_snapshots_for_stats(conn, market="spot", limit=top_n)
        if not symbols:
            return
        now = datetime.now(timezone.utc)
        for sym in symbols:
            ath, atl = await asyncio.to_thread(fetch_ath_atl, self.rest, sym, market="spot")
            cap = lookup_market_cap(sym, caps)
            with self.db.session() as conn:
                self.db.update_market_stats(
                    conn,
                    symbol=sym,
                    market="spot",
                    market_cap_usdt=cap,
                    ath_price=ath,
                    atl_price=atl,
                    stats_updated_at=now,
                )
            await asyncio.sleep(0.08)

    async def market_stats_loop(self, stop: asyncio.Event) -> None:
        interval = float(self.config.get("runtime", {}).get("market_stats_seconds", 600))
        logger.info("Market stats enricher started (every %.0fs)", interval)
        while not stop.is_set():
            try:
                await self._enrich_market_stats_once()
            except Exception as exc:
                logger.warning("Market stats enricher error: %s", exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def daily_report_loop(self, stop: asyncio.Event) -> None:
        """北京时间 0 点生成上一日盈亏报表。"""
        from datetime import timedelta

        from analysis.daily_report import generate_and_save_daily_report, yesterday_shanghai
        from core.timezone_util import now_shanghai

        async def _catch_up_yesterday() -> None:
            yday = yesterday_shanghai()
            with self.db.session() as conn:
                if self.db.has_daily_report(conn, yday):
                    return
            try:
                generate_and_save_daily_report(self.db, yday)
                logger.info("Daily PnL report catch-up generated for %s", yday)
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
                generate_and_save_daily_report(self.db, yday)
                logger.info("Daily PnL report generated for %s", yday)
            except Exception as exc:
                logger.warning("Daily report generation failed: %s", exc)

    async def stale_cleanup_loop(self, stop: asyncio.Event) -> None:
        """北京时间 00:05 清理低效持仓槽位。"""
        from datetime import timedelta

        from core.stale_position import load_stale_cleanup_config
        from core.timezone_util import SHANGHAI, now_shanghai

        cfg = load_stale_cleanup_config(self.config)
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
                with self.db.session() as conn:
                    records = self.paper.run_stale_cleanup(
                        conn, cleanup_at, self.rest, self.config
                    )
                if records:
                    logger.info(
                        "Stale cleanup closed %d position(s) at %s",
                        len(records),
                        cleanup_at.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M %Z"),
                    )
            except Exception as exc:
                logger.warning("Stale cleanup failed: %s", exc)

    async def run(self) -> None:
        Path("logs").mkdir(exist_ok=True)
        with self.db.session() as conn:
            self.paper.init_run(conn)
            self.futures_paper.restore_from_db(conn)

        ws = BinanceWSClient(
            self.on_ticker,
            spot_enabled=self.config.get("markets", {}).get("spot", {}).get("enabled", True),
            futures_enabled=self.config.get("markets", {}).get("usdt_m", {}).get("enabled", True),
        )
        stop = asyncio.Event()
        GracefulShutdown(lambda: (self._persist_runtime_state(), stop.set()))

        health_port = self.config.get("runtime", {}).get("health_port", 8080)
        dash_cfg = self.config.get("dashboard", {})
        runtime = self.config.get("runtime", {})
        api_mode = str(runtime.get("api_mode", "embedded"))
        api_port = dash_cfg.get("api_port", 8000)
        internal_port = int(runtime.get("internal_api_port", 8081))
        api_host = dash_cfg.get("api_host", "0.0.0.0")

        set_monitor(self)
        # Monitor 进程始终持有写库与 paper 执行器；external 模式下 :8081 为写 API，不可 read_only
        app = create_app(
            self.config,
            config_manager=self.config_manager,
            read_only=False,
            write_proxy_url=None,
        )

        async def run_api(port: int) -> None:
            import uvicorn

            cfg = uvicorn.Config(app, host=api_host, port=port, log_level="info")
            server = uvicorn.Server(cfg)
            await server.serve()

        async def persist_loop() -> None:
            while not stop.is_set():
                await asyncio.sleep(60)
                self._persist_runtime_state()

        tasks = [
            ws.run(),
            self.poll_listings(),
            run_health_server(health_port, self.health, stop_event=stop),
            persist_loop(),
            self.position_patrol_loop(stop),
            self.config_watch_loop(stop),
            self.market_stats_loop(stop),
            self.market_quotes_refresh_loop(stop),
            self.gainer_scan_loop(stop),
            self.daily_report_loop(stop),
            self.stale_cleanup_loop(stop),
        ]
        if api_mode == "external":
            logger.info("API mode external — internal write API on :%s", internal_port)
            tasks.append(run_api(internal_port))
        else:
            logger.info("API mode embedded — dashboard API on :%s", api_port)
            tasks.append(run_api(api_port))

        await asyncio.gather(*tasks)


def main() -> None:
    parser = argparse.ArgumentParser(description="Binance pump live monitor")
    parser.add_argument("-c", "--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--aggressive", action="store_true", help="妖币激进模式")
    args = parser.parse_args()

    config = load_config(args.config)
    if args.aggressive:
        config = apply_aggressive_mode({**config, "aggressive_mode": {**config.get("aggressive_mode", {}), "enabled": True}})

    monitor = LiveMonitor(config, aggressive=args.aggressive, config_path=args.config)
    try:
        asyncio.run(monitor.run())
    except KeyboardInterrupt:
        logger.info("Monitor stopped")


if __name__ == "__main__":
    main()
