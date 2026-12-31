#!/usr/bin/env python3
"""Live 监控主程序 — Spot + USDT-M WebSocket。

LiveMonitor 现为组合根：装配 live.services.*，自身保留配置/状态/健康检查与 run()。
服务间通信见 live/ports.py（进程内端口注入，非消息队列）。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.db import Database
from binance.futures_metrics import FuturesMetricsClient
from binance.rest_client import BinanceRestClient
from binance.ws_client import BinanceWSClient
from core.alert_manager import AlertManager
from core.config_manager import ConfigManager
from core.listing_detector import ListingDetector
from core.models import AlertLevel, Market, ScoreBreakdown
from core.resonance import ResonanceTracker
from core.rolling_window import RollingWindowStore
from core.scoring.engine import ScoringEngine
from core.sell_detector import SellDetector
from core.signal_sources import (
    BinanceMarketSource,
    SignalSourceRegistry,
    UpbitListingSource,
)
from core.symbol_registry import SymbolRegistry
from core.upbit_listing import UpbitListingDetector, UpbitListingEvent
from core.upbit_x import UpbitXListingDetector
from exchanges import (
    ExchangeId,
    ExchangeRouter,
    MarketKind as XMarketKind,
    build_market_clients,
    build_trading_clients,
)
from live.api_embed import build_monitor_api_app
from live.state import MonitorState
from live.services.listing import ListingService
from live.services.notify import NotifyService
from live.services.open_flow import OpenFlowService
from live.services.patrol import PatrolService
from live.services.scan import ScanService
from onchain.provider import create_onchain_provider
from runtime.health_server import run_health_server
from runtime.persistence import GracefulShutdown
from runtime.state_store import (
    get_venue_runtime_state,
    load_monitor_stats,
    load_resonance,
    save_monitor_stats,
    save_resonance,
    save_signal_sources,
    set_venue_runtime_state,
)
from trading.live_futures import LiveFuturesExecutor
from trading.live_spot import LiveSpotExecutor
from trading.models import TradeRecord
from trading.mode_util import is_binance_demo, trading_mode
from trading.wallets import DualWalletLedger

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler("logs/monitor.log"), logging.StreamHandler()],
)
logger = logging.getLogger("monitor")

class LiveMonitor:

    @property
    def config(self) -> dict:
        return self.state.config

    @config.setter
    def config(self, value: dict) -> None:
        self.state.replace_config(value)

    def __init__(self, config: dict, *, aggressive: bool = False, config_path: str | Path = "config.yaml") -> None:
        self.config_path = Path(config_path)
        self.aggressive = aggressive
        self.config_manager = ConfigManager(self.config_path, aggressive_cli=aggressive)
        self.config_manager.add_listener(self.apply_config)
        self.state = MonitorState(config=config)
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
        self.live_spot = LiveSpotExecutor(
            config, self.db, run_id="live", wallets=self.wallets
        )
        self.live_futures = LiveFuturesExecutor(
            config, self.db, self.wallets, run_id="live"
        )
        self._bind_executors(config)
        self.registry = SymbolRegistry()
        self.listing = ListingDetector(config)
        self.upbit = UpbitListingDetector(config)
        self.upbit_x = UpbitXListingDetector(config)
        self.signal_sources = SignalSourceRegistry()
        self.binance_market_source = BinanceMarketSource()
        self.upbit_listing_source = UpbitListingSource()
        self.signal_sources.register(self.binance_market_source)
        self.signal_sources.register(self.upbit_listing_source)
        self._sync_upbit_source_flags(config)
        self._init_exchange_router(config)
        self.windows = RollingWindowStore()
        self.resonance = ResonanceTracker.from_config(config)
        self.onchain = create_onchain_provider(config)
        self._restore_runtime_state()
        # 组合根：装配应用服务（进程内端口注入，见 live/ports.py）
        self.notify = NotifyService(self)
        self.open_flow = OpenFlowService(self)
        self.patrol = PatrolService(self)
        self.listings = ListingService(self)
        self.scan = ScanService(self)

    def _init_exchange_router(self, config: dict) -> None:
        """多交易所行情客户端 + 择优路由（资金按所隔离在后续交易层）。"""
        ex_cfg = config.get("exchanges") or {}
        self.exchange_markets = build_market_clients(config)
        self.exchange_traders = build_trading_clients(config)
        pref_raw = ex_cfg.get("preference") or ["binance", "okx", "bitget"]
        preference: list[ExchangeId] = []
        for name in pref_raw:
            try:
                preference.append(ExchangeId(str(name).lower()))
            except ValueError:
                continue
        self.exchange_router = ExchangeRouter(
            self.exchange_markets,
            preference=preference or [ExchangeId.BINANCE],
            best_price=bool(ex_cfg.get("best_price", True)),
        )
        logger.info(
            "Exchange router ready: markets=%s traders=%s best_price=%s",
            [e.value for e in self.exchange_markets],
            [e.value for e in self.exchange_traders],
            ex_cfg.get("best_price", True),
        )


    def _restore_runtime_state(self) -> None:
        with self.db.session() as conn:
            self.state.apply_persisted_stats(load_monitor_stats(self.db, conn))
            load_resonance(self.db, conn, self.resonance)
            funding = get_venue_runtime_state(
                self.db, conn, "futures_funding", exchange="binance"
            )
            if isinstance(funding, dict):
                self.state.funding_last_slot = funding.get("last_slot")
            pumps = get_venue_runtime_state(
                self.db, conn, "futures_pump_store", exchange="binance"
            )
            if isinstance(pumps, dict):
                self.state.futures_pump_store = pumps

    def _persist_runtime_state(self) -> None:
        with self.db.session() as conn:
            save_resonance(self.db, conn, self.resonance)
            save_monitor_stats(self.db, conn, self.state.stats)
            # 只读 API 总览无 monitor_ref，靠库快照展示信号源状态
            try:
                save_signal_sources(self.db, conn, self.signal_sources.statuses())
            except Exception as exc:
                logger.debug("persist signal_sources failed: %s", exc)
            set_venue_runtime_state(
                self.db,
                conn,
                "futures_funding",
                {"last_slot": self.state.funding_last_slot},
                exchange="binance",
            )
            set_venue_runtime_state(
                self.db,
                conn,
                "futures_pump_store",
                self.state.pump_store_for_persist(),
                exchange="binance",
            )

    def _bind_executors(self, config: dict) -> None:
        """Live 监控只走币安 Demo/实盘下单；不再实例化本地 paper 开仓执行器。"""
        mode = trading_mode(config)
        if mode == "paper":
            logger.warning(
                "Live monitor ignores trading.mode=paper — opens go through Binance "
                "Demo/live executors only (set TRADING_MODE=binance_demo)"
            )
        self.paper = self.live_spot
        self.futures_paper = self.live_futures
        logger.info(
            "Trading executors: exchange-only mode=%s (spot+futures via Binance API)",
            mode,
        )
        long_trig = (
            (config.get("trading") or {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("long", {})
            or {}
        )
        short_trig = (
            (config.get("trading") or {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("short", {})
            or {}
        )
        logger.info(
            "Futures open gates: aggressive=%s long_min=%.0f long_modes=%s short_modes=%s",
            self.aggressive,
            float(long_trig.get("min_score", 0) or 0),
            long_trig.get("modes"),
            short_trig.get("modes"),
        )

    def apply_config(self, config: dict) -> None:
        """热加载：更新内存中的策略配置，不中断 WebSocket。"""
        self.config = config
        self.scoring = ScoringEngine(config)
        self.scoring.set_pump_config(config.get("pump", {}))
        self.sell_detector = SellDetector(config, self.scoring, aggressive=self.aggressive)
        self.alert_manager.update_from_config(config)
        self.live_spot.reload_config(config)
        self.live_futures.reload_config(config)
        self._bind_executors(config)
        rc = config.get("alerts", {}).get("resonance", {})
        self.resonance.window_seconds = rc.get("window_seconds", self.resonance.window_seconds)
        self.resonance.bonus_score = rc.get("bonus_score", self.resonance.bonus_score)
        self.resonance.min_score_each_side = rc.get("min_score_each_side", self.resonance.min_score_each_side)
        self.resonance.suppress_individual = rc.get("suppress_individual", self.resonance.suppress_individual)
        self.listing.cfg = config.get("listing", {})
        self.listing.keywords_en = self.listing.cfg.get("keywords", {}).get("en", [])
        self.listing.keywords_zh = self.listing.cfg.get("keywords", {}).get("zh", [])
        self.upbit.reload(config)
        self.upbit_x.reload(config)
        self._init_exchange_router(config)
        logger.info("Config hot-reloaded")

    def _spot_volume_filter(self) -> dict:
        return self.config.get("filters", {}).get("spot", {})

    def _passes_liquidity(self, symbol: str, quote_volume_24h: float | None = None) -> bool:
        filt = self._spot_volume_filter()
        if not filt.get("volume_filter_enabled", False):
            return True
        min_vol = float(filt.get("min_quote_volume_24h", 1_000_000))
        vol = quote_volume_24h if quote_volume_24h is not None else self.state.volume_cache.get(symbol)
        if vol is None:
            return True
        return vol >= min_vol

    def _liquidity_skip_reason(self, symbol: str, quote_volume_24h: float | None = None) -> str | None:
        if self._passes_liquidity(symbol, quote_volume_24h):
            return None
        vol = quote_volume_24h or self.state.volume_cache.get(symbol, 0)
        min_vol = float(self._spot_volume_filter().get("min_quote_volume_24h", 1_000_000))
        return f"low liquidity ({vol/1e6:.2f}M < {min_vol/1e6:.1f}M 24h vol)"

    def _prior_alert_context(self, symbol: str, signal_time: datetime) -> tuple[float | None, float | None]:
        prior = self.state.symbol_pump_alerts.get(symbol)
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
        self.state.symbol_pump_alerts[symbol] = {
            "time": signal_time,
            "chg_4h": float(getattr(metrics, "change_4h_pct", 0) or 0),
        }


    def exchange_wallets(self) -> dict[str, float]:
        """Demo/实盘：从交易所读余额；本地 paper：读 DualWalletLedger。"""
        if is_binance_demo(self.config) or trading_mode(self.config) == "live":
            spot = float(self.live_spot.get_balance())
            fut = float(self.live_futures.get_wallet_balance())
            return {"spot": round(spot, 2), "usdt_m": round(fut, 2)}
        return self.wallets.snapshot()

    def _sync_upbit_source_flags(self, config: dict | None = None) -> None:
        cfg = (config or self.config).get("upbit") or {}
        xcfg = (cfg.get("x") or {}) if isinstance(cfg.get("x"), dict) else {}
        # open_futures=true → 信号源 force_open（强制开多）
        self.upbit_listing_source.set_policy(
            enabled=bool(cfg.get("enabled", True)),
            social_enabled=bool(xcfg.get("enabled", True)),
            force_open=bool(cfg.get("open_futures", True)),
            force_open_side="LONG",
        )

    def _refresh_health_wallets(self) -> None:
        """后台刷新余额缓存。/health 不能在事件循环里同步打交易所。"""
        try:
            balance = float(self.paper.get_balance())
            wallets = self.exchange_wallets()
        except Exception as exc:
            logger.debug("health wallet refresh failed: %s", exc)
            return
        self.state.health_balance = balance
        self.state.health_wallets = {
            "spot": float(wallets.get("spot") or 0),
            "usdt_m": float(wallets.get("usdt_m") or 0),
        }

    def health(self) -> dict:
        self._sync_upbit_source_flags()
        futures_open = 0
        try:
            with self.db.session() as conn:
                restore = getattr(self.futures_paper, "restore_from_db", None)
                if callable(restore):
                    restore(conn)
            futures_open = len(self.futures_paper.get_open_positions())
        except Exception:
            futures_open = len(self.futures_paper.get_open_positions())
        return {
            "status": "ok",
            "tickers_processed": self.state.stats["tickers"],
            "alerts": self.state.stats["alerts"],
            "started": self.state.stats["started"],
            "balance": float(self.state.health_balance or 0),
            "wallets": dict(self.state.health_wallets or {}),
            "trading_mode": trading_mode(self.config),
            "futures_open": futures_open,
            "live_futures_enabled": self.live_futures.enabled,
            "config_last_reload": self.config_manager.last_reload_at,
            "aggressive_mode": self.aggressive,
            "signal_sources": self.signal_sources.statuses(),
        }


    def _maybe_wipe_legacy_trading_data(self, conn) -> None:
        """切换币安 Demo/实盘时，一次性清空本地纸面开单历史。

        触发条件（任一）：
        - 环境变量 WIPE_TRADING_DATA=1 / true / yes
        - 交易所模式且尚未做过 trading_data_wiped_for_exchange
        """
        import os

        forced = (os.environ.get("WIPE_TRADING_DATA") or "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        exchange = is_binance_demo(self.config) or trading_mode(self.config) == "live"
        already = get_venue_runtime_state(
            self.db, conn, "trading_data_wiped_for_exchange", exchange="binance"
        )
        if not forced and not (exchange and not already):
            return
        counts = self.db.wipe_trading_data(conn, keep_alerts=True, keep_market_snapshots=True)
        set_venue_runtime_state(
            self.db,
            conn,
            "trading_data_wiped_for_exchange",
            {
                "wiped": True,
                "mode": trading_mode(self.config),
                "forced": forced,
                "counts": counts,
            },
            exchange="binance",
        )
        logger.info("Wiped legacy trading data for exchange mode: %s", counts)

    def _seed_exchange_balance_snapshots(self, conn) -> None:
        """首次成功读取模拟盘资金后写入快照 + 月初/总盈亏基准。

        基准 = 仅合约权益（系统已收敛为币安 USDT-M）。
        - 余额为 0 / 读失败不写（避免把月初基准污染成 0）
        - 旧基准含现货时升到 v3（仅合约）
        - RESET_EXCHANGE_BASELINE=1 时强制按当前权益重种
        """
        if not (is_binance_demo(self.config) or trading_mode(self.config) == "live"):
            return
        import os
        from datetime import datetime, timezone

        from trading.exchange_balances import fetch_exchange_total_equity

        force_reset = (os.environ.get("RESET_EXCHANGE_BASELINE") or "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        cfg_baseline = self.config.get("trading", {}).get("exchange_baseline_usdt")
        try:
            cfg_baseline_f = float(cfg_baseline) if cfg_baseline is not None else 0.0
        except (TypeError, ValueError):
            cfg_baseline_f = 0.0

        existing = get_venue_runtime_state(
            self.db, conn, "exchange_baseline_equity", exchange="binance"
        )
        existing_eq = 0.0
        existing_ver = 0
        if isinstance(existing, dict):
            try:
                existing_eq = float(existing.get("equity") or 0)
            except (TypeError, ValueError):
                existing_eq = 0.0
            try:
                existing_ver = int(existing.get("version") or 0)
            except (TypeError, ValueError):
                existing_ver = 0

        snap = fetch_exchange_total_equity(self.config, rest=self.rest)
        if not snap or float(snap.get("equity") or 0) <= 0:
            try:
                fut_equity = float(self.live_futures.get_wallet_equity())
            except Exception:
                try:
                    fut_equity = float(self.live_futures.get_wallet_balance())
                except Exception as exc:
                    logger.warning("Read futures Demo balance failed: %s", exc)
                    fut_equity = 0.0
            if fut_equity <= 0:
                logger.warning(
                    "Skip exchange baseline seed: futures=%.2f (wait for Demo funds)",
                    fut_equity,
                )
                return
            snap = {
                "equity": round(fut_equity, 2),
                "spot": 0.0,
                "spot_usdt": 0.0,
                "spot_stables_ex_usdt": 0.0,
                "spot_alts": 0.0,
                "usdt_m": round(fut_equity, 2),
                "includes_stables": False,
                "version": 4,
            }

        fut_equity = float(snap.get("usdt_m") or snap.get("equity") or 0)
        # 配置优先：合约初始本金（如 Demo 5000），不再用含现货的旧 15000
        total = cfg_baseline_f if cfg_baseline_f > 0 else fut_equity

        need_write = (
            force_reset
            or existing_eq <= 0
            or existing_ver < 4
            or (cfg_baseline_f > 0 and abs(existing_eq - cfg_baseline_f) > 0.5)
        )

        if need_write:
            payload = {
                "equity": round(total, 2),
                "spot": 0.0,
                "spot_usdt": 0.0,
                "spot_stables_ex_usdt": 0.0,
                "spot_alts": 0.0,
                "usdt_m": round(fut_equity if fut_equity > 0 else total, 2),
                "includes_stables": False,
                "version": 4,
                "mode": trading_mode(self.config),
                "forced_reset": force_reset,
                "config_override": cfg_baseline_f if cfg_baseline_f > 0 else None,
            }
            set_venue_runtime_state(
                self.db,
                conn,
                "exchange_baseline_equity",
                payload,
                exchange="binance",
            )
            logger.info(
                "Exchange equity baseline set to %.2f U (futures-only v4)",
                total,
            )

        has_fut_snap = conn.execute(
            """SELECT 1 FROM account_snapshots
               WHERE run_id='live' AND COALESCE(wallet,'usdt_m')='usdt_m' LIMIT 1"""
        ).fetchone()
        if has_fut_snap:
            return

        now = datetime.now(timezone.utc)
        self.db.insert_account_snapshot(
            conn,
            timestamp=now,
            balance_usdt=fut_equity,
            event="exchange_sync",
            run_id="live",
            delta_usdt=0.0,
            wallet="usdt_m",
        )


    # --- service facades (compat) ---

    def _push_dashboard_event(self, payload: dict) -> None:
        return self.notify.push_dashboard_event(payload=payload)

    def _notify_trade(
            self,
            *,
            action: str,
            symbol: str,
            market: str,
            side: str,
            price: float,
            rec=None,
            alert_type: str = "",
            reason: str = "",
            balance: float | None = None,
        ) -> None:
        return self.notify.notify_trade(action=action, symbol=symbol, market=market, side=side, price=price, rec=rec, alert_type=alert_type, reason=reason, balance=balance)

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
            exchange: str = "binance",
        ) -> None:
        return await self.open_flow.emit_buy_from_alert(conn=conn, symbol=symbol, market=market, alert_type=alert_type, level=level, score=score, price=price, metrics=metrics, signal_time=signal_time, alert_id=alert_id, interval=interval, quote_volume_24h=quote_volume_24h, exchange=exchange)

    def _open_venue_spot_buy(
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
        return self.open_flow.open_venue_spot_buy(conn=conn, venue=venue, symbol=symbol, price=price, signal_time=signal_time, alert_type=alert_type, alert_level=alert_level, score=score, score_breakdown=score_breakdown, alert_id=alert_id)

    async def poll_listings(self) -> None:
        return await self.listings.poll_listings()

    async def poll_upbit_listings(self) -> None:
        return await self.listings.poll_upbit_listings()

    async def poll_upbit_x_listings(self) -> None:
        return await self.listings.poll_upbit_x_listings()

    def _resolve_binance_price(self, symbol: str, *, market: str) -> float:
        return self.listings.resolve_binance_price(symbol=symbol, market=market)

    def _fetch_binance_tradable(self, *, want_spot: bool = True, want_futures: bool = True) -> tuple[set[str], set[str]]:
        return self.listings.fetch_binance_tradable(want_spot=want_spot, want_futures=want_futures)

    async def _emit_upbit_notice(self, events: list[UpbitListingEvent]) -> None:
        return await self.listings.emit_upbit_notice(events=events)

    async def _upbit_open_routed(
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
        return await self.listings.upbit_open_routed(conn=conn, base=base, market=market, score=score, signal_time=signal_time, alert_id=alert_id, title=title)

    async def _emit_listing(self, ev) -> None:
        return await self.listings.emit_listing(ev=ev)

    async def on_ticker(self, ticker: dict, market: str) -> None:
        return await self.scan.on_ticker(ticker=ticker, market=market)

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
        return await self.scan.analyze_symbol(symbol=symbol, market=market, price=price, quote_volume_24h=quote_volume_24h, change_24h_pct=change_24h_pct, source=source)

    async def _emit_futures_from_alert(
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
        return await self.open_flow.emit_futures_from_alert(conn=conn, symbol=symbol, market=market, alert_type=alert_type, level=level, score=score, price=price, signal_time=signal_time, alert_id=alert_id, exchange=exchange)

    def _futures_venue_targets(self, preferred_exchange: str | None = None) -> list[str]:
        return self.open_flow.futures_venue_targets(preferred_exchange=preferred_exchange)

    def _open_venue_futures(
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
        return self.open_flow.open_venue_futures(conn=conn, venue=venue, symbol=symbol, side=side, price=price, margin_usdt=margin_usdt, signal_time=signal_time, alert_type=alert_type, alert_level=alert_level, score=score, reason=reason, alert_id=alert_id)

    async def _open_futures_intent(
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
        return await self.open_flow.open_futures_intent(symbol=symbol, side=side, price=price, alert_type=alert_type, reason=reason, signal_time=signal_time, alert_level=alert_level, score=score, alert_id=alert_id, size_mult=size_mult, max_hold_hours=max_hold_hours, preferred_exchange=preferred_exchange, entry_details=entry_details)

    def _short_follow_confirm_hints(self, symbol: str) -> tuple[float | None, bool]:
        return self.open_flow.short_follow_confirm_hints(symbol=symbol)

    async def _maybe_open_short_exhaustion(self, symbol: str, price: float) -> None:
        return await self.open_flow.maybe_open_short_exhaustion(symbol=symbol, price=price)

    async def _maybe_open_futures_technical(
            self,
            symbol: str,
            price: float,
            *,
            quote_volume_24h: float | None = None,
            change_1m_pct: float = 0.0,
            change_5m_pct: float = 0.0,
        ) -> None:
        return await self.open_flow.maybe_open_futures_technical(symbol=symbol, price=price, quote_volume_24h=quote_volume_24h, change_1m_pct=change_1m_pct, change_5m_pct=change_5m_pct)

    async def _emit_sell_alert(self, hit: PatrolHit) -> None:
        return await self.patrol.emit_sell_alert(hit=hit)

    async def _run_position_patrol(self) -> None:
        return await self.patrol.run_position_patrol()

    async def _run_venue_spot_patrol(self) -> None:
        return await self.patrol.run_venue_spot_patrol()

    async def _run_futures_patrol(self) -> None:
        return await self.patrol.run_futures_patrol()

    async def _run_venue_futures_patrol(self) -> None:
        return await self.patrol.run_venue_futures_patrol()

    async def funding_settle_loop(self, stop: asyncio.Event) -> None:
        return await self.patrol.funding_settle_loop(stop=stop)

    async def _maybe_settle_funding(self) -> None:
        return await self.patrol.maybe_settle_funding()

    async def position_patrol_loop(self, stop: asyncio.Event) -> None:
        return await self.patrol.position_patrol_loop(stop=stop)

    async def config_watch_loop(self, stop: asyncio.Event) -> None:
        return await self.scan.config_watch_loop(stop=stop)

    async def _refresh_market_quotes_once(self) -> int:
        return await self.scan.refresh_market_quotes_once()

    async def _refresh_venue_market_quotes_once(self, venue: str) -> int:
        return await self.scan.refresh_venue_market_quotes_once(venue=venue)

    async def _snapshot_venue_equity_once(self) -> None:
        return await self.scan.snapshot_venue_equity_once()

    async def _run_gainer_scan_market(
            self,
            market: Market,
            *,
            top_n: int,
            min_vol: float,
            min_chg: float,
            cooldown_min: float,
        ) -> int:
        return await self.scan.run_gainer_scan_market(market=market, top_n=top_n, min_vol=min_vol, min_chg=min_chg, cooldown_min=cooldown_min)

    async def _run_gainer_scan_once(self) -> None:
        return await self.scan.run_gainer_scan_once()

    async def gainer_scan_loop(self, stop: asyncio.Event) -> None:
        return await self.scan.gainer_scan_loop(stop=stop)

    async def market_quotes_refresh_loop(self, stop: asyncio.Event) -> None:
        return await self.scan.market_quotes_refresh_loop(stop=stop)

    async def _enrich_market_stats_once(self) -> None:
        return await self.scan.enrich_market_stats_once()

    async def market_stats_loop(self, stop: asyncio.Event) -> None:
        return await self.scan.market_stats_loop(stop=stop)

    async def daily_report_loop(self, stop: asyncio.Event) -> None:
        return await self.scan.daily_report_loop(stop=stop)

    async def stale_cleanup_loop(self, stop: asyncio.Event) -> None:
        return await self.scan.stale_cleanup_loop(stop=stop)

    async def run(self) -> None:
        Path("logs").mkdir(exist_ok=True)
        with self.db.session() as conn:
            self._maybe_wipe_legacy_trading_data(conn)
            self.paper.init_run(conn)
            self.futures_paper.restore_from_db(conn)
            self._seed_exchange_balance_snapshots(conn)
        try:
            from trading.reconcile_positions import reconcile_local_positions_from_exchange

            reconcile_local_positions_from_exchange(
                self.db,
                self.config,
                rest=self.rest,
                monitor_ref=self,
            )
        except Exception as exc:
            logger.warning("Initial exchange position reconcile failed: %s", exc)

        # TradFi 股票永续名单：缓存优先，再尝试 exchangeInfo 刷新
        try:
            from core.tradfi_stocks import (
                load_stock_perp_cache,
                refresh_stock_perp_symbols_from_rest,
            )

            load_stock_perp_cache(self.config)
            refresh_stock_perp_symbols_from_rest(self.rest, self.config)
        except Exception as exc:
            logger.warning("TradFi stock perps bootstrap failed: %s", exc)

        # 启动即写入信号源快照，避免只读 API 总览空白等待首轮 persist_loop
        try:
            self._persist_runtime_state()
        except Exception as exc:
            logger.debug("Initial runtime persist failed: %s", exc)

        ws_cfg = self.config.get("websocket") or {}
        fut_fallbacks = ws_cfg.get("futures_fallback_urls")
        if isinstance(fut_fallbacks, str):
            fut_fallbacks = [fut_fallbacks]
        ws = BinanceWSClient(
            self.scan.on_ticker,
            # 强制关闭现货 WS；仅订阅币安合约
            spot_enabled=False,
            futures_enabled=self.config.get("markets", {}).get("usdt_m", {}).get("enabled", True),
            reconnect_delay=float(ws_cfg.get("reconnect_delay_seconds", 5) or 5),
            recv_timeout=float(ws_cfg.get("recv_timeout_seconds", 20) or 20),
            futures_url=str(ws_cfg.get("futures_url") or "").strip() or None,
            futures_fallback_urls=fut_fallbacks,
            on_stream_error=self.binance_market_source.note_error,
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

        app = build_monitor_api_app(
            self.config,
            monitor=self,
            config_manager=self.config_manager,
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

        async def health_wallet_loop() -> None:
            while not stop.is_set():
                await asyncio.to_thread(self._refresh_health_wallets)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=20)
                except asyncio.TimeoutError:
                    pass

        tasks = [
            ws.run(),
            self.listings.poll_listings(),
            self.listings.poll_upbit_listings(),
            self.listings.poll_upbit_x_listings(),
            run_health_server(health_port, self.health, stop_event=stop),
            persist_loop(),
            health_wallet_loop(),
            self.patrol.position_patrol_loop(stop),
            self.patrol.funding_settle_loop(stop),
            self.scan.config_watch_loop(stop),
            self.scan.market_stats_loop(stop),
            self.scan.market_quotes_refresh_loop(stop),
            self.scan.gainer_scan_loop(stop),
            self.scan.daily_report_loop(stop),
            self.scan.stale_cleanup_loop(stop),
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

    config = ConfigManager(args.config, aggressive_cli=args.aggressive).get_effective()

    monitor = LiveMonitor(config, aggressive=args.aggressive, config_path=args.config)
    try:
        asyncio.run(monitor.run())
    except KeyboardInterrupt:
        logger.info("Monitor stopped")


if __name__ == "__main__":
    main()
