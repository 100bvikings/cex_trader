#!/usr/bin/env python3
"""Live 监控主程序 — Spot + USDT-M WebSocket。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
from core.upbit_listing import UpbitListingDetector, UpbitListingEvent, format_upbit_telegram
from core.upbit_x import UpbitXListingDetector
from exchanges import (
    ExchangeId,
    ExchangeRouter,
    MarketKind as XMarketKind,
    build_market_clients,
    build_trading_clients,
)
from exchanges.alert_route import attach_venue_to_signal
from exchanges.venue_exec import (
    extract_venue_buy_fill,
    list_venue_futures_positions,
    place_venue_futures_market_close,
    place_venue_futures_market_open,
    place_venue_spot_market_buy,
    place_venue_spot_market_sell,
    record_venue_fill_trade,
    record_venue_futures_trade,
    spot_buy_size_usdt,
)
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
from core.venue_futures_patrol import evaluate_venue_futures_hard_stops
from core.venue_spot_patrol import evaluate_venue_spot_hard_stops
from core.symbol_registry import SymbolRegistry
from notifier.telegram import notify_signal, notify_trade, send_telegram
from onchain.provider import create_onchain_provider
from api.app import create_app, set_monitor
from api.serializers import alert_signal_to_dict
from runtime.event_bus import bus
from runtime.event_forwarder import forward_event
from runtime.health_server import run_health_server
from runtime.persistence import GracefulShutdown
from runtime.state_store import (
    get_venue_runtime_state,
    load_monitor_stats,
    load_resonance,
    save_monitor_stats,
    save_resonance,
    set_venue_runtime_state,
)
from core.futures_patrol import evaluate_futures_positions
from core.futures_signals import (
    check_short_exhaustion,
    note_pump_for_short,
    should_open_long_on_alert,
    technical_opens_enabled,
    update_pump_peak,
)
from core.futures_strategy import intents_from_technical
from core.profit_management import hedge_intent_for_spot_buy, sector_of_symbol
from core.scalp_reversal import detect_rebound_long
from core.trend_context import allow_long
from trading.funding import parse_premium_index, should_settle_slot
from trading.live_futures import LiveFuturesExecutor
from trading.live_spot import LiveSpotExecutor
from trading.models import TradeRecord, TradeSignal
from trading.mode_util import is_binance_demo, trading_mode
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
        self._init_exchange_router(config)
        self.windows = RollingWindowStore()
        self.resonance = ResonanceTracker.from_config(config)
        self.onchain = create_onchain_provider(config)
        self._hot_symbols: set[str] = set()
        self._volume_cache: dict[str, float] = {}
        self._gainer_scan_ts: dict[str, datetime] = {}
        self._symbol_pump_alerts: dict[str, dict] = {}
        self._futures_pump_store: dict[str, dict] = {}
        self._futures_tech_last: dict[str, datetime] = {}
        self._sector_heat: dict[str, float] = {}
        self._funding_last_slot: str | None = None
        self._stats = {"tickers": 0, "alerts": 0, "started": datetime.now(timezone.utc).isoformat()}
        self._restore_runtime_state()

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

    def _push_dashboard_event(self, payload: dict) -> None:
        asyncio.create_task(bus.publish(payload))
        forward_event(self.config, payload)

    def _restore_runtime_state(self) -> None:
        with self.db.session() as conn:
            stats = load_monitor_stats(self.db, conn)
            if stats:
                self._stats.update({k: stats[k] for k in ("tickers", "alerts") if k in stats})
            load_resonance(self.db, conn, self.resonance)
            funding = get_venue_runtime_state(
                self.db, conn, "futures_funding", exchange="binance"
            )
            if isinstance(funding, dict):
                self._funding_last_slot = funding.get("last_slot")
            pumps = get_venue_runtime_state(
                self.db, conn, "futures_pump_store", exchange="binance"
            )
            if isinstance(pumps, dict):
                self._futures_pump_store = pumps

    def _persist_runtime_state(self) -> None:
        with self.db.session() as conn:
            save_resonance(self.db, conn, self.resonance)
            save_monitor_stats(self.db, conn, self._stats)
            set_venue_runtime_state(
                self.db,
                conn,
                "futures_funding",
                {"last_slot": self._funding_last_slot},
                exchange="binance",
            )
            # 序列化 datetime
            serializable = {}
            for sym, meta in self._futures_pump_store.items():
                row = dict(meta)
                t = row.get("time")
                if isinstance(t, datetime):
                    row["time"] = t.isoformat()
                serializable[sym] = row
            set_venue_runtime_state(
                self.db,
                conn,
                "futures_pump_store",
                serializable,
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
        """TG：只在真实开/平仓成功时推送（评分告警默认不推）。"""
        bal = balance
        if bal is None and rec is not None:
            bal = getattr(rec, "balance_after", None)
        notify_trade(
            self.config,
            action=action,
            symbol=symbol,
            market=market,
            side=side,
            price=price,
            cost_usdt=getattr(rec, "cost_usdt", None) if rec is not None else None,
            pnl_pct=getattr(rec, "pnl_pct", None) if rec is not None else None,
            pnl_usdt=getattr(rec, "pnl_usdt", None) if rec is not None else None,
            balance=bal,
            alert_type=alert_type,
            reason=reason,
            order_no=getattr(rec, "order_no", None) if rec is not None else None,
        )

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
        if market != Market.SPOT or alert_type not in ("PUMP_SPOT", "RESONANCE", "LISTING_LIVE"):
            return
        venue = (exchange or "binance").lower()
        # 现货同样：4h 定趋势，1h 找点；顶部拒收禁多（保住本金）
        entry_cs: list[Candle] = []
        trend_cs: list[Candle] | None = None
        try:
            mtf = (self.config.get("trading") or {}).get("mtf") or {}
            entry_iv = str(mtf.get("entry_interval", "1h"))
            trend_iv = str(mtf.get("trend_interval", "4h"))
            limit = int(
                (self.config.get("trading") or {})
                .get("futures_paper", {})
                .get("technical", {})
                .get("kline_limit", 140)
            )
            raw_e = self.rest.get_klines(symbol, entry_iv, market="spot", limit=limit)
            entry_cs = [Candle.from_kline(k) for k in raw_e]
            if trend_iv != entry_iv:
                raw_t = self.rest.get_klines(symbol, trend_iv, market="spot", limit=limit)
                trend_cs = [Candle.from_kline(k) for k in raw_t]
            ok, why = allow_long(
                entry_candles=entry_cs or [],
                trend_candles=trend_cs,
                config=self.config,
                style="structure",
            )
            if entry_cs and not ok:
                logger.info("Skip spot BUY %s: %s", symbol, why)
                return
        except Exception as exc:
            logger.debug("Spot MTF filter %s failed: %s", symbol, exc)
        prior_chg, prior_hours = self._prior_alert_context(symbol, signal_time)
        # 急跌锤子：缩小仓位、缩短持仓（风险厌恶快进快出）
        size_mult = 1.0
        max_hold = None
        if entry_cs:
            scalp = detect_rebound_long(entry_cs, self.config, trend_candles=trend_cs)
            if scalp:
                size_mult = float(scalp.size_mult)
                max_hold = float(scalp.max_hold_hours)
                score.details["scalp"] = True
                score.details["size_mult"] = size_mult * float(
                    score.details.get("size_mult") or 1.0
                )
                score.details["spot_scalp_reason"] = scalp.reason

        self._record_pump_alert(symbol, signal_time, metrics)
        alert_level_s = level.value if hasattr(level, "value") else str(level)
        breakdown = score.to_dict() if hasattr(score, "to_dict") else {}
        open_all = bool((self.config.get("exchanges") or {}).get("open_on_all", True))
        venue_targets: list[str] = []
        if open_all:
            # 币安 + 所有已配置交易密钥的所
            venue_targets = ["binance"]
            for ex_id in self.exchange_traders:
                if ex_id.value not in venue_targets:
                    venue_targets.append(ex_id.value)
        else:
            venue_targets = [venue]

        for v in venue_targets:
            if v == "binance":
                continue  # 币安走下方 live 路径
            rec = self._open_venue_spot_buy(
                conn,
                venue=v,
                symbol=symbol,
                price=price,
                signal_time=signal_time,
                alert_type=alert_type,
                alert_level=alert_level_s,
                score=float(score.total),
                score_breakdown=breakdown,
                alert_id=alert_id,
            )
            if rec:
                logger.info(
                    "Venue BUY %s on %s @ %s $%s [%s]",
                    symbol,
                    v,
                    price,
                    rec.cost_usdt,
                    rec.order_no,
                )
                self._notify_trade(
                    action="open",
                    symbol=symbol,
                    market="spot",
                    side="BUY",
                    price=price,
                    rec=rec,
                    alert_type=alert_type,
                )

        # 非全开且择优不是币安：只在其它所下单，结束
        if not open_all and venue != "binance":
            return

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
        # 币安：走交易所执行器（实下后镜像流水；持仓 UI 仍以交易所为准）
        rec = self.paper.on_buy_signal(ts, conn)
        if rec:
            if alert_id:
                self.db.link_alert_trade(conn, alert_id, rec.order_no)
            if rec.position_id is not None and max_hold is not None:
                self.db.set_runtime_state(
                    conn,
                    f"pos_meta:{rec.position_id}",
                    {"style": "scalp", "max_hold_hours": max_hold, "market": "spot"},
                )
            logger.info(
                "Paper BUY %s @ %s $%s [%s] (alert %s)%s",
                symbol,
                price,
                rec.cost_usdt,
                rec.order_no,
                interval,
                f" scalp×{size_mult:g}" if size_mult < 0.99 else "",
            )
            self._notify_trade(
                action="open",
                symbol=symbol,
                market="spot",
                side="BUY",
                price=price,
                rec=rec,
                alert_type=alert_type,
            )
            # 可选：现货不确定时小单合约对冲（默认关闭）
            hedge = hedge_intent_for_spot_buy(
                symbol=symbol, spot_score=float(score.total), config=self.config
            )
            if hedge and self.futures_paper.enabled:
                try:
                    # 对冲必须用合约价，不能复用现货价
                    hpx = self._resolve_binance_price(symbol, market="usdt_m") or float(price)
                    hrec = self.futures_paper.open_position(
                        conn,
                        symbol=symbol,
                        side=hedge["side"],
                        price=hpx,
                        margin_usdt=float(hedge["margin_usdt"]),
                        signal_time=signal_time,
                        alert_type=hedge["alert_type"],
                        alert_level="B",
                        score=float(hedge["score"]),
                    )
                    if hrec:
                        logger.info(
                            "Spot hedge %s %s margin=%s (%s)",
                            hedge["side"],
                            symbol,
                            hedge["margin_usdt"],
                            hedge["reason"],
                        )
                        self._notify_trade(
                            action="open",
                            symbol=symbol,
                            market="usdt_m",
                            side=str(hedge["side"]),
                            price=price,
                            rec=hrec,
                            alert_type=str(hedge["alert_type"]),
                            reason=str(hedge.get("reason") or "spot_hedge"),
                        )
                except Exception as exc:
                    logger.info("Skip spot hedge %s: %s", symbol, exc)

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
        """OKX/Bitget 等：只所内市价买，禁止本地开仓；仅真实成交记流水，持仓只认交易所。"""
        base = symbol.upper()[:-4] if symbol.upper().endswith("USDT") else symbol.upper()
        quote = spot_buy_size_usdt(self.config)
        try:
            order = place_venue_spot_market_buy(
                self.exchange_traders,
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
                self.db,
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
                self.db.link_alert_trade(conn, alert_id, order_no)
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

    def exchange_wallets(self) -> dict[str, float]:
        """Demo/实盘：从交易所读余额；本地 paper：读 DualWalletLedger。"""
        if is_binance_demo(self.config) or trading_mode(self.config) == "live":
            spot = float(self.live_spot.get_balance())
            fut = float(self.live_futures.get_wallet_balance())
            return {"spot": round(spot, 2), "usdt_m": round(fut, 2)}
        return self.wallets.snapshot()

    def health(self) -> dict:
        return {
            "status": "ok",
            "tickers_processed": self._stats["tickers"],
            "alerts": self._stats["alerts"],
            "started": self._stats["started"],
            "balance": self.paper.get_balance(),
            "wallets": self.exchange_wallets(),
            "trading_mode": trading_mode(self.config),
            "futures_open": len(self.futures_paper.get_open_positions()),
            "live_futures_enabled": self.live_futures.enabled,
            "config_last_reload": self.config_manager.last_reload_at,
            "aggressive_mode": self.aggressive,
        }

    async def poll_listings(self) -> None:
        while True:
            interval = self.config.get("listing", {}).get("poll_interval_seconds", 180)
            try:
                binance = self.config.get("binance") or {}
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
                new_spot = self.registry.diff("spot", spot)
                for sym in new_spot:
                    ev = self.listing.check_new_trading(sym, "spot")
                    await self._emit_listing(ev)
                if fut:
                    new_fut = self.registry.diff("usdt_m", fut)
                    for sym in new_fut:
                        # 合约新 TRADING：告警并用合约价尝试开多
                        ev = self.listing.check_new_trading(sym, "usdt_m")
                        await self._emit_listing(ev)
                for ev in self.listing.poll_announcements(spot):
                    await self._emit_listing(ev)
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
            cfg = self.config.get("upbit") or {}
            interval = float(cfg.get("poll_interval_seconds", 5))
            if not bool(cfg.get("enabled", True)):
                await asyncio.sleep(max(interval, 1.0))
                continue
            try:
                events = self.upbit.poll()
                fail_streak = 0
                if events:
                    by_notice: dict[str, list[UpbitListingEvent]] = {}
                    for ev in events:
                        by_notice.setdefault(ev.notice_id, []).append(ev)
                    for notice_events in by_notice.values():
                        await self._emit_upbit_notice(notice_events)
            except Exception as exc:
                fail_streak += 1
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
            cfg = self.config.get("upbit") or {}
            xcfg = (cfg.get("x") or {}) if isinstance(cfg.get("x"), dict) else {}
            interval = float(xcfg.get("poll_interval_seconds", cfg.get("poll_interval_seconds", 15)))
            if not bool(cfg.get("enabled", True)) or not bool(xcfg.get("enabled", True)):
                await asyncio.sleep(max(interval, 5.0))
                continue
            try:
                events = self.upbit_x.poll()
                if events:
                    by_notice: dict[str, list[UpbitListingEvent]] = {}
                    for ev in events:
                        by_notice.setdefault(ev.notice_id, []).append(ev)
                    for notice_events in by_notice.values():
                        await self._emit_upbit_notice(notice_events)
            except Exception as exc:
                logger.warning("Upbit X listing poll error: %s", exc)
            await asyncio.sleep(max(interval, 5.0))

    def _resolve_binance_price(self, symbol: str, *, market: str) -> float:
        """现货/合约价格分流：合约用 mark→last→合约K线；现货用 ticker→现货K线。"""
        m = (market or "spot").lower()
        try:
            if m in ("usdt_m", "futures", "perp"):
                try:
                    px = float(self.rest.get_futures_mark_price(symbol) or 0)
                    if px > 0:
                        return px
                except Exception:
                    pass
                try:
                    px = float(self.rest.get_futures_price(symbol) or 0)
                    if px > 0:
                        return px
                except Exception:
                    pass
                raw = self.rest.get_klines(symbol, "1m", limit=1, market="usdt_m")
                return float(raw[-1][4]) if raw else 0.0
            try:
                px = float(self.rest.get_spot_price(symbol) or 0)
                if px > 0:
                    return px
            except Exception:
                pass
            raw = self.rest.get_klines(symbol, "1m", limit=1, market="spot")
            return float(raw[-1][4]) if raw else 0.0
        except Exception as exc:
            logger.info("Binance price resolve failed %s %s: %s", market, symbol, exc)
            return 0.0

    def _fetch_binance_tradable(self, *, want_spot: bool = True, want_futures: bool = True) -> tuple[set[str], set[str]]:
        """现货 / 合约 exchangeInfo 独立拉取，互不影响。"""
        binance = self.config.get("binance") or {}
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

    async def _emit_upbit_notice(self, events: list[UpbitListingEvent]) -> None:
        """同一 notice：TG 推一次；多所择优/回退开仓（币安没有则 OKX/Bitget）。"""
        if not events:
            return
        cfg = self.config.get("upbit") or {}
        open_spot = bool(cfg.get("open_spot", True))
        open_fut = bool(cfg.get("open_futures", True))
        head = events[0]

        venue_lines: list[str] = []
        rows: list[tuple[str, bool, bool]] = []
        for ev in events:
            symbol = f"{ev.base}USDT"
            avail = self.exchange_router.availability(ev.base)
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
                self.config,
            )

        score = ScoreBreakdown(total=100, catalyst=100)
        with self.db.session() as conn:
            for ev, (symbol, on_spot, on_fut) in zip(events, rows):
                signal = AlertSignal(
                    symbol=symbol,
                    market=Market.SPOT if on_spot else Market.USDT_M,
                    alert_type="UPBIT_LISTING",
                    level=AlertLevel.S,
                    score=score,
                    price=0.0,
                    metrics=compute_pump_metrics(
                        [], Market.SPOT, self.config.get("pump", {})
                    ),
                    signal_time=ev.detected_at,
                    message=(
                        f"🇰🇷[UPBIT] {ev.title}\n"
                        + "\n".join(venue_lines)
                        + f"\n{ev.url}"
                    ),
                )
                self._stats["alerts"] += 1
                self.alert_manager.should_emit(signal)
                attach_venue_to_signal(signal, self.exchange_router)
                bal = self.paper.get_balance()
                self._push_dashboard_event(
                    {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
                )
                alert_id = self.alert_manager.log_alert(conn, signal, run_id="live")

                opened_any = False
                if open_spot:
                    opened_any = (
                        await self._upbit_open_routed(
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
                        await self._upbit_open_routed(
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
        """多所择优开仓：有交易对的所里选最优 ask；币安走现有 paper/futures，其它所记路由并可选 demo 实下。"""
        route = self.exchange_router.pick_entry(base, market)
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
                if ex not in self.exchange_traders:
                    logger.warning("Upbit route %s: no trading client", ex.value)
                    return False
                rec = self._open_venue_spot_buy(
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
                    self._notify_trade(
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
            rec = self.paper.on_buy_signal(ts, conn)
            if rec and alert_id:
                self.db.link_alert_trade(conn, alert_id, rec.order_no)
            if rec:
                self._notify_trade(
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

        ok = await self._open_futures_intent(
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

    async def _emit_listing(self, ev) -> None:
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
            metrics=compute_pump_metrics([], mkt, self.config.get("pump", {})),
            signal_time=ev.detected_at,
            message=f"{ev.title}\n{ev.url}",
        )
        if self.alert_manager.should_emit(signal):
            attach_venue_to_signal(signal, self.exchange_router)
            self._stats["alerts"] += 1
            bal = self.paper.get_balance()
            notify_signal(signal, self.config, bal)
            self._push_dashboard_event(
                {"type": "alert", "data": alert_signal_to_dict(signal), "balance": bal}
            )
            with self.db.session() as conn:
                alert_id = self.alert_manager.log_alert(conn, signal, run_id="live")
                if ev.event_type != "LISTING_LIVE":
                    return
                if is_fut:
                    # 合约新上线：用合约价开多
                    fprice = self._resolve_binance_price(ev.symbol, market="usdt_m")
                    if fprice > 0:
                        ok = await self._open_futures_intent(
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
                price = self._resolve_binance_price(ev.symbol, market="spot")
                if price > 0:
                    ts = TradeSignal(
                        symbol=ev.symbol, market="spot", side="buy", price=price,
                        alert_type=ev.event_type, alert_level=AlertLevel.S,
                        score=score, signal_time=ev.detected_at,
                    )
                    rec = self.paper.on_buy_signal(ts, conn)
                    if rec and alert_id:
                        self.db.link_alert_trade(conn, alert_id, rec.order_no)
                    if rec:
                        self._notify_trade(
                            action="open",
                            symbol=ev.symbol,
                            market="spot",
                            side="BUY",
                            price=price,
                            rec=rec,
                            alert_type=ev.event_type,
                        )

    async def on_ticker(self, ticker: dict, market: str) -> None:
        self._stats["tickers"] += 1
        sym = ticker.get("s", "")
        if not sym.endswith("USDT"):
            return
        price = float(ticker.get("c", 0) or 0)
        # 衰竭开空：即使未达泵阈值，也跟踪已记录的泵币价格
        if market == "usdt_m" and sym in self._futures_pump_store and price > 0:
            await self._maybe_open_short_exhaustion(sym, price)

        w = self.windows.update_from_ticker(ticker)
        mkt = Market.SPOT if market == "spot" else Market.USDT_M
        pump_cfg = self.config.get("pump", {}).get(mkt.value, {})
        th_1m = pump_cfg.get("rolling_1m", {}).get("min_price_change_pct", 3)
        th_5m = pump_cfg.get("rolling_5m", {}).get("min_price_change_pct", 8)
        chg_1m = w.change_pct(60)
        chg_5m = w.change_pct(300)

        try:
            qvol = float(ticker.get("q", 0) or 0)
            if qvol > 0:
                self._volume_cache[sym] = qvol
        except (TypeError, ValueError):
            qvol = 0.0

        # 技术共振多空：有量 + 有波动时节流评估（不要求达到泵阈值）
        if market == "usdt_m" and price > 0:
            await self._maybe_open_futures_technical(
                sym,
                price,
                quote_volume_24h=qvol or self._volume_cache.get(sym),
                change_1m_pct=chg_1m,
                change_5m_pct=chg_5m,
            )

        if chg_1m < th_1m and chg_5m < th_5m:
            return

        await self._analyze_symbol(sym, mkt, price, quote_volume_24h=self._volume_cache.get(sym))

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
            # 板块轮动：更新板块热度，热点板块加分
            sec = sector_of_symbol(symbol)
            chg24 = float(metrics.change_24h_pct or 0)
            prev = float(self._sector_heat.get(sec, chg24))
            self._sector_heat[sec] = prev * 0.7 + chg24 * 0.3
            rot = (
                self.config.get("trading", {})
                .get("profit_management", {})
                .get("sector_rotation", {})
                or {}
            )
            if rot.get("enabled", True):
                ranked = sorted(self._sector_heat.items(), key=lambda kv: kv[1], reverse=True)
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
            # 跨所聚合后择优：一条告警绑定一个执行所
            route = attach_venue_to_signal(signal, self.exchange_router)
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
                    exchange=signal.exchange,
                )
                await self._emit_futures_from_alert(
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
            logger.debug("Analyze %s failed: %s", symbol, exc)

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
        """合约开仓：可选跟多；泵告警记入衰竭开空候选。open_on_all 时多所都试。"""
        if not self.futures_paper.enabled:
            return
        # 共振合并后 market 可能被改成 SPOT，仍用 alert_type 判断
        is_fut_alert = alert_type in ("PUMP_USDT_M", "RESONANCE") or market == Market.USDT_M
        if is_fut_alert:
            note_pump_for_short(
                self._futures_pump_store,
                symbol=symbol,
                price=price,
                score=score.total,
                signal_time=signal_time,
                alert_type=alert_type,
                config=self.config,
            )
        if should_open_long_on_alert(
            self.config,
            alert_type=alert_type,
            alert_level=level.value,
            score=score.total,
        ):
            await self._open_futures_intent(
                symbol=symbol,
                side="LONG",
                price=price,
                alert_type=alert_type,
                reason=f"告警跟多 {alert_type}/{level.value} score={score.total:.1f}",
                signal_time=signal_time,
                alert_level=level.value,
                score=score.total,
                alert_id=alert_id,
                preferred_exchange=exchange,
            )

    def _futures_venue_targets(self, preferred_exchange: str | None = None) -> list[str]:
        open_all = bool((self.config.get("exchanges") or {}).get("open_on_all", True))
        if open_all:
            out = ["binance"]
            for ex_id in self.exchange_traders:
                if ex_id.value not in out:
                    out.append(ex_id.value)
            return out
        pref = (preferred_exchange or "binance").lower()
        return [pref]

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
        """OKX/Bitget 合约所内开仓；只记流水，不建本地仓。"""
        base = symbol.upper()[:-4] if symbol.upper().endswith("USDT") else symbol.upper()
        lev = int(
            getattr(self.futures_paper, "default_leverage", 0)
            or (self.config.get("trading", {}).get("futures_paper", {}) or {}).get(
                "default_leverage", 5
            )
        )
        try:
            order = place_venue_futures_market_open(
                self.exchange_traders,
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
                self.db,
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
                self.db.link_alert_trade(conn, alert_id, order_no)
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
        self._notify_trade(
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
    ) -> bool:
        if not self.futures_paper.enabled:
            return False
        # 合约开仓统一用合约价（避免现货/共振路径传入现货价）
        fpx = self._resolve_binance_price(symbol, market="usdt_m")
        if fpx > 0:
            price = fpx
        if price <= 0:
            return False
        now = signal_time or datetime.now(timezone.utc)
        base = float(
            getattr(self.futures_paper, "fixed_margin_usdt", 0)
            or (self.config.get("trading", {}).get("futures_paper", {}) or {}).get(
                "fixed_margin_usdt", 200
            )
        )
        margin = base
        rot = (
            self.config.get("trading", {})
            .get("profit_management", {})
            .get("sector_rotation", {})
            or {}
        )
        if rot.get("enabled", True):
            sec = sector_of_symbol(symbol)
            ranked = sorted(self._sector_heat.items(), key=lambda kv: kv[1], reverse=True)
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

        opened_any = False
        targets = self._futures_venue_targets(preferred_exchange)
        with self.db.session() as conn:
            for venue in targets:
                if venue != "binance":
                    if self._open_venue_futures(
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
                    rec = self.futures_paper.open_position(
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
                    continue
                if not rec:
                    continue
                opened_any = True
                if rec.position_id is not None and (
                    max_hold_hours is not None or str(alert_type).startswith("FUT_SCALP")
                ):
                    self.db.set_runtime_state(
                        conn,
                        f"pos_meta:{rec.position_id}",
                        {
                            "style": "scalp" if str(alert_type).startswith("FUT_SCALP") else "structure",
                            "alert_type": alert_type,
                            "max_hold_hours": float(
                                max_hold_hours
                                if max_hold_hours is not None
                                else (
                                    (self.config.get("trading") or {})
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
                    self.db.link_alert_trade(conn, alert_id, rec.order_no)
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
                self._notify_trade(
                    action="open",
                    symbol=symbol,
                    market="usdt_m",
                    side=side,
                    price=price,
                    rec=rec,
                    alert_type=alert_type,
                    reason=reason,
                )
                self._push_dashboard_event(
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

    async def _maybe_open_short_exhaustion(self, symbol: str, price: float) -> None:
        if not self.futures_paper.enabled or price <= 0:
            return
        now = datetime.now(timezone.utc)
        update_pump_peak(self._futures_pump_store, symbol, price)
        intent = check_short_exhaustion(
            self._futures_pump_store,
            symbol=symbol,
            price=price,
            now=now,
            config=self.config,
        )
        if not intent:
            return
        await self._open_futures_intent(
            symbol=symbol,
            side="SHORT",
            price=price,
            alert_type=intent.alert_type,
            reason=intent.reason,
            signal_time=now,
            score=float(intent.score or 0),
        )

    async def _maybe_open_futures_technical(
        self,
        symbol: str,
        price: float,
        *,
        quote_volume_24h: float | None = None,
        change_1m_pct: float = 0.0,
        change_5m_pct: float = 0.0,
    ) -> None:
        if not self.futures_paper.enabled or not technical_opens_enabled(self.config):
            return
        tech = self.config.get("trading", {}).get("futures_paper", {}).get("technical", {}) or {}
        min_qvol = float(tech.get("min_quote_volume_24h", 5_000_000))
        min_move = float(tech.get("min_move_pct", 1.0))
        qvol = float(quote_volume_24h or 0)
        tracked = symbol in self._futures_pump_store or symbol in self._hot_symbols
        if qvol < min_qvol and not tracked:
            return
        if abs(change_1m_pct) < min_move and abs(change_5m_pct) < min_move and not tracked:
            return
        cooldown = float(tech.get("cooldown_minutes", 45))
        now = datetime.now(timezone.utc)
        last = self._futures_tech_last.get(symbol)
        if last and (now - last).total_seconds() < cooldown * 60:
            return
        self._futures_tech_last[symbol] = now
        # 1h 入场结构 + 4h 趋势确认（也可配置 intervals 逐个评估）
        intervals = list(tech.get("intervals") or [tech.get("interval") or "1h", "4h"])
        entry_iv = str(intervals[0])
        trend_iv = str(intervals[1] if len(intervals) > 1 else intervals[0])
        limit = int(tech.get("kline_limit", 120))
        try:
            raw = self.rest.get_klines(symbol, entry_iv, market="usdt_m", limit=limit)
            candles = [Candle.from_kline(k) for k in raw]
            trend_candles = candles
            if trend_iv != entry_iv:
                raw_t = self.rest.get_klines(
                    symbol, trend_iv, market="usdt_m", limit=limit
                )
                trend_candles = [Candle.from_kline(k) for k in raw_t]
        except Exception as exc:
            logger.debug("Futures tech klines %s failed: %s", symbol, exc)
            return
        if len(candles) < 40:
            return
        intents = intents_from_technical(
            candles,
            self.config,
            symbol=symbol,
            price=price,
            trend_candles=trend_candles,
        )
        # 4h 只做大趋势确认，不用 4h 单独开单（1h 找点位）
        mtf = (self.config.get("trading") or {}).get("mtf") or {}
        allow_htf_entry = bool(mtf.get("allow_htf_alone_entry", False))
        if (
            allow_htf_entry
            and not intents
            and trend_iv != entry_iv
            and len(trend_candles) >= 40
        ):
            intents = intents_from_technical(
                trend_candles,
                self.config,
                symbol=symbol,
                price=price,
                trend_candles=trend_candles,
            )
        long_on = (
            self.config.get("trading", {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("long", {})
            .get("enabled", True)
        )
        short_on = (
            self.config.get("trading", {})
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
            await self._open_futures_intent(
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
        close_pct = float(getattr(sell, "close_pct", 100) or 100)
        with self.db.session() as conn:
            alert_id = self.alert_manager.log_alert(conn, signal, run_id="live")
            if close_pct < 99.9 and hasattr(self.paper, "manual_close"):
                rec = self.paper.manual_close(
                    conn,
                    int(pos["id"]),
                    price=sell.price,
                    pct=close_pct,
                    signal_time=sell.signal_time,
                )
            else:
                rec = self.paper.on_sell_signal(ts, pos["id"], conn)
            if rec:
                # 记录分批档位，避免重复触发
                key = getattr(sell, "level_key", None)
                if key:
                    taken = set(pos.get("_partial_taken") or [])
                    taken.add(str(key))
                    pos["_partial_taken"] = list(taken)
                    self.db.set_runtime_state(
                        conn, f"partial_tp:{pos['id']}", list(taken)
                    )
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
                self._notify_trade(
                    action="close",
                    symbol=sell.symbol,
                    market="spot",
                    side="SELL",
                    price=sell.price,
                    rec=rec,
                    alert_type=sell.alert_type,
                    reason=sell.reason,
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
        if positions:
            patrol_intervals = sell_patrol_kline_intervals(self.config)
            with self.db.session() as conn:
                for pos in positions:
                    saved = self.db.get_runtime_state(conn, f"partial_tp:{pos['id']}")
                    if isinstance(saved, list):
                        pos["_partial_taken"] = saved
                    meta = self.db.get_runtime_state(conn, f"pos_meta:{pos['id']}")
                    if isinstance(meta, dict):
                        pos["_pos_meta"] = meta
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
        await self._run_venue_spot_patrol()
        await self._run_futures_patrol()
        await self._run_venue_futures_patrol()

    async def _run_venue_spot_patrol(self) -> None:
        """OKX/Bitget 合成现货仓硬止损（不在本地 positions 表，币安巡检覆盖不到）。"""
        from api.venue_market import get_venue_klines
        from api.venue_portfolio import (
            build_venue_open_positions,
            load_persisted_venue_spot_basis,
            load_venue_spot_trade_basis,
            save_persisted_venue_spot_basis,
        )
        from core.models import Candle
        from exchanges.okx_costs import fetch_okx_spot_fill_basis
        from exchanges.registry import fetch_venue_accounts
        from exchanges.types import ExchangeId

        venues = [
            v
            for v in ("okx", "bitget")
            if ExchangeId(v) in self.exchange_traders
            and hasattr(self.exchange_traders[ExchangeId(v)], "place_market_sell")
        ]
        if not venues:
            return

        now = datetime.now(timezone.utc)
        for venue in venues:
            try:
                accounts = fetch_venue_accounts(self.config, venue=venue)
                row = accounts[0] if accounts else {}
                if not row.get("connected"):
                    continue
                with self.db.session() as conn:
                    trade_basis = load_venue_spot_trade_basis(conn, venue=venue)
                    persisted = load_persisted_venue_spot_basis(conn, venue)
                    fired = self.db.get_runtime_state(conn, f"venue_sl_cooldown:{venue}")
                    if not isinstance(fired, dict):
                        fired = {}
                if venue == "okx":
                    try:
                        fill_basis = fetch_okx_spot_fill_basis(
                            self.exchange_traders[ExchangeId.OKX]
                        )
                        trade_basis = {**trade_basis, **fill_basis}
                    except Exception as exc:
                        logger.info("venue spot patrol OKX fills: %s", exc)
                positions = build_venue_open_positions(
                    self.config,
                    venue=venue,
                    account_row=row,
                    trade_basis=trade_basis,
                    persisted_basis=persisted,
                )
                with self.db.session() as conn:
                    save_persisted_venue_spot_basis(conn, venue, persisted)

                def _fetch(sym: str, _v=venue) -> list[Candle]:
                    raw = get_venue_klines(
                        self.config,
                        venue=_v,
                        symbol=sym,
                        interval="15m",
                        market="spot",
                        limit=80,
                    )
                    return [Candle.from_kline(k) for k in (raw or []) if k]

                hits = evaluate_venue_spot_hard_stops(
                    venue=venue,
                    positions=positions,
                    sell_detector=self.sell_detector,
                    fetch_candles=_fetch,
                    config=self.config,
                    signal_time=now,
                )
                for hit in hits:
                    symbol = hit.sell.symbol
                    cool_key = symbol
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
                    base = symbol[:-4] if symbol.endswith("USDT") else symbol
                    qty = float(hit.position.get("free_quantity") or hit.position.get("quantity") or 0)
                    if qty <= 0:
                        continue
                    try:
                        order = place_venue_spot_market_sell(
                            self.exchange_traders,
                            venue=venue,
                            base=base,
                            quantity=qty,
                        )
                    except Exception as exc:
                        logger.warning(
                            "Venue SL sell failed %s on %s pnl=%.2f%%: %s",
                            symbol,
                            venue,
                            hit.pnl_pct,
                            exc,
                        )
                        continue
                    fill = (order or {}).get("fill") if isinstance(order, dict) else None
                    logger.info(
                        "Venue SL SELL %s on %s pnl=%.2f%% type=%s fill=%s",
                        symbol,
                        venue,
                        hit.pnl_pct,
                        hit.sell.alert_type,
                        fill,
                    )
                    fired[cool_key] = now.isoformat()
                    with self.db.session() as conn:
                        self.db.set_runtime_state(conn, f"venue_sl_cooldown:{venue}", fired)
                        # 清掉该币持久化成本
                        basis = load_persisted_venue_spot_basis(conn, venue)
                        if symbol in basis:
                            basis.pop(symbol, None)
                            save_persisted_venue_spot_basis(conn, venue, basis)
                        try:
                            from exchanges.venue_exec import record_venue_fill_trade

                            px = float((fill or {}).get("price") or hit.sell.price or 0)
                            fqty = float((fill or {}).get("quantity") or qty)
                            cost = float((fill or {}).get("cost_usdt") or px * fqty)
                            if px > 0 and fqty > 0 and cost > 0:
                                record_venue_fill_trade(
                                    self.db,
                                    conn,
                                    venue=venue,
                                    symbol=symbol,
                                    price=px,
                                    cost_usdt=cost,
                                    quantity=fqty,
                                    signal_time=now,
                                    alert_type=str(hit.sell.alert_type),
                                    alert_level="A",
                                    score=0.0,
                                    score_breakdown={
                                        "venue_stop": True,
                                        "pnl_pct": hit.pnl_pct,
                                        "reason": hit.sell.reason,
                                    },
                                    exchange_order_id=str((fill or {}).get("order_id") or "")
                                    or None,
                                    mode="venue",
                                    side="sell",
                                )
                        except Exception as exc:
                            logger.info("venue SL trade log skipped: %s", exc)
                    try:
                        self._notify_trade(
                            action="close",
                            symbol=symbol,
                            market="spot",
                            side="SELL",
                            price=float(hit.sell.price or 0),
                            rec=None,
                            alert_type=str(hit.sell.alert_type),
                            reason=f"{venue} {hit.sell.reason}",
                        )
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("venue spot patrol %s failed: %s", venue, exc)

    async def _run_futures_patrol(self) -> None:
        positions = self.futures_paper.get_open_positions()
        if not positions:
            return
        risk = self.config.get("scoring", {}).get("sell_risk", {})
        fut_risk = {
            **risk,
            **(self.config.get("trading", {}).get("futures_paper", {}).get("risk") or {}),
        }
        with self.db.session() as conn:
            # 先刷新极值
            marks = self.rest.get_futures_prices(sorted({p["symbol"] for p in positions}))
            for pos in positions:
                px = marks.get(pos["symbol"])
                if px:
                    self.futures_paper.update_extremes(conn, int(pos["id"]), mark_price=px)
            # 恢复分批档位 / 快进快出持仓元数据
            opens = list(self.futures_paper.get_open_positions())
            for pos in opens:
                saved = self.db.get_runtime_state(conn, f"partial_tp:{pos['id']}")
                if isinstance(saved, list):
                    pos["_partial_taken"] = saved
                meta = self.db.get_runtime_state(conn, f"pos_meta:{pos['id']}")
                if isinstance(meta, dict):
                    pos["_pos_meta"] = meta
            hits = evaluate_futures_positions(
                positions=opens,
                rest=self.rest,
                risk=fut_risk,
                db=self.db,
                config=self.config,
            )
            for hit in hits:
                pos = hit.position
                close_pct = float(getattr(hit.sell, "close_pct", 100) or 100)
                rec = self.futures_paper.close_position(
                    conn,
                    int(pos["id"]),
                    price=hit.mark_price,
                    pct=close_pct,
                    alert_type=hit.sell.alert_type,
                )
                if rec:
                    key = getattr(hit.sell, "level_key", None)
                    if key and close_pct < 99.9:
                        taken = set(pos.get("_partial_taken") or [])
                        taken.add(str(key))
                        pos["_partial_taken"] = list(taken)
                        self.db.set_runtime_state(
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
                    self._notify_trade(
                        action="close",
                        symbol=pos["symbol"],
                        market="usdt_m",
                        side=str(pos.get("position_side") or "LONG"),
                        price=hit.mark_price,
                        rec=rec,
                        alert_type=hit.sell.alert_type,
                        reason=getattr(hit.sell, "reason", "") or "",
                    )

    async def _run_venue_futures_patrol(self) -> None:
        """OKX/Bitget 所内合约硬止损（不在本地 positions，币安合约巡检覆盖不到）。"""
        from exchanges.types import ExchangeId

        venues = [
            v
            for v in ("okx", "bitget")
            if ExchangeId(v) in self.exchange_traders
            and hasattr(self.exchange_traders[ExchangeId(v)], "place_futures_market_close")
            and hasattr(self.exchange_traders[ExchangeId(v)], "list_futures_positions")
        ]
        if not venues:
            return

        now = datetime.now(timezone.utc)
        for venue in venues:
            try:
                with self.db.session() as conn:
                    fired = self.db.get_runtime_state(conn, f"venue_fut_sl_cooldown:{venue}")
                    if not isinstance(fired, dict):
                        fired = {}
                positions = list_venue_futures_positions(
                    self.exchange_traders, venue=venue
                )
                # 缺 mark 时用行情补
                for pos in positions:
                    if float(pos.get("mark_price") or 0) > 0:
                        continue
                    base = str(pos.get("base") or "")
                    if not base:
                        continue
                    try:
                        client = self.exchange_traders[ExchangeId(venue)]
                        q = client.market.get_quote(XMarketKind.USDT_M, base)
                        if q and float(q.last or 0) > 0:
                            pos["mark_price"] = float(q.last)
                    except Exception:
                        pass
                hits = evaluate_venue_futures_hard_stops(
                    venue=venue,
                    positions=positions,
                    config=self.config,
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
                            self.exchange_traders,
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
                    with self.db.session() as conn:
                        self.db.set_runtime_state(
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
                                    self.db,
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
                        self._notify_trade(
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

    async def funding_settle_loop(self, stop: asyncio.Event) -> None:
        """按标准 8h 档位结算资金费（纸面）。"""
        interval = float(
            self.config.get("trading", {}).get("futures_paper", {}).get("funding_check_seconds", 60)
        )
        logger.info("Funding settle loop started (every %.0fs)", interval)
        while not stop.is_set():
            try:
                await self._maybe_settle_funding()
            except Exception as exc:
                logger.warning("Funding settle error: %s", exc)
            interval = float(
                self.config.get("trading", {})
                .get("futures_paper", {})
                .get("funding_check_seconds", 60)
            )
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def _maybe_settle_funding(self) -> None:
        # 币安 Demo/实盘由交易所结算资金费，跳过本地扣减
        if is_binance_demo(self.config) or trading_mode(self.config) == "live":
            return
        if not self.futures_paper.enabled or not self.futures_paper.funding_enabled:
            return
        positions = self.futures_paper.get_open_positions()
        if not positions:
            return
        now = datetime.now(timezone.utc)
        ok, slot_key = should_settle_slot(now=now, last_settled_key=self._funding_last_slot)
        if not ok:
            return
        symbols = sorted({p["symbol"] for p in positions})
        rates: dict[str, float] = {}
        marks: dict[str, float] = {}
        for sym in symbols:
            try:
                raw = self.rest.get_premium_index(sym)
                if isinstance(raw, list):
                    raw = raw[0] if raw else {}
                info = parse_premium_index(raw)
                rates[sym] = float(info["last_funding_rate"])
                marks[sym] = float(info["mark_price"])
            except Exception as exc:
                logger.debug("premiumIndex %s failed: %s", sym, exc)
        if not rates:
            return
        with self.db.session() as conn:
            settled = self.futures_paper.settle_funding(
                conn, rates=rates, mark_prices=marks, timestamp=now, slot_key=slot_key
            )
        self._funding_last_slot = slot_key
        if settled:
            logger.info("Funding slot %s settled %d position(s)", slot_key, len(settled))

    async def position_patrol_loop(self, stop: asyncio.Event) -> None:
        runtime = self.config.get("runtime", {})
        interval = float(runtime.get("position_patrol_seconds", 60))
        patrol_list = sell_patrol_kline_intervals(self.config)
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
                        self.db,
                        self.config,
                        rest=self.rest,
                        monitor_ref=self,
                    )
                await self._run_position_patrol()
            except Exception as exc:
                logger.warning("Position patrol loop error: %s", exc)
            ticks += 1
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
        for r in rows:
            r["exchange"] = "binance"
        attach_market_caps(rows, caps)
        total = 0
        with self.db.session() as conn:
            n = self.db.bulk_upsert_market_snapshots(conn, rows)
            total += n
            removed = self.db.delete_market_snapshots_not_in(
                conn, trading_symbols, market="spot", exchange="binance"
            )
            if removed:
                logger.info("Purged %d non-trading binance market snapshots", removed)
        # OKX / Bitget：公开 ticker 落库（短周期涨幅暂为 0）
        total += await self._refresh_venue_market_quotes_once("okx")
        total += await self._refresh_venue_market_quotes_once("bitget")
        return total

    async def _refresh_venue_market_quotes_once(self, venue: str) -> int:
        from api.venue_market import list_venue_quotes
        from exchanges.registry import _venue_enabled
        from exchanges.types import ExchangeId

        try:
            eid = ExchangeId(venue)
        except ValueError:
            return 0
        if not _venue_enabled(self.config, eid):
            return 0

        def _pull() -> list[dict[str, Any]]:
            page = list_venue_quotes(
                self.config,
                venue=venue,
                market="spot",
                order_by="quote_volume_24h",
                order_dir="desc",
                limit=5000,
                offset=0,
            )
            now = datetime.now(timezone.utc)
            out: list[dict[str, Any]] = []
            for item in page.get("items") or []:
                sym = str(item.get("symbol") or "")
                if not sym.endswith("USDT"):
                    continue
                price = float(item.get("price") or 0)
                if price <= 0:
                    continue
                out.append(
                    {
                        "exchange": venue,
                        "symbol": sym,
                        "market": "spot",
                        "price": price,
                        "change_1m_pct": float(item.get("change_1m_pct") or 0),
                        "change_5m_pct": float(item.get("change_5m_pct") or 0),
                        "change_1h_pct": float(item.get("change_1h_pct") or 0),
                        "change_24h_pct": float(item.get("change_24h_pct") or 0),
                        "quote_volume_24h": float(item.get("quote_volume_24h") or 0),
                        "updated_at": now,
                    }
                )
            return out

        try:
            rows = await asyncio.to_thread(_pull)
        except Exception as exc:
            logger.warning("Venue %s market quotes refresh failed: %s", venue, exc)
            return 0
        if not rows:
            return 0
        symbols = {r["symbol"] for r in rows}
        with self.db.session() as conn:
            n = self.db.bulk_upsert_market_snapshots(conn, rows)
            removed = self.db.delete_market_snapshots_not_in(
                conn, symbols, market="spot", exchange=venue
            )
            if removed:
                logger.info("Purged %d stale %s market snapshots", removed, venue)
        return n

    async def _snapshot_venue_equity_once(self) -> None:
        """各所权益写入 account_snapshots，供资金曲线按所隔离。"""
        from exchanges.registry import fetch_venue_accounts

        now = datetime.now(timezone.utc)
        try:
            accounts = await asyncio.to_thread(fetch_venue_accounts, self.config)
        except Exception as exc:
            logger.debug("venue equity snapshot failed: %s", exc)
            return
        for row in accounts:
            vid = str(row.get("id") or row.get("exchange") or "").lower()
            if not vid:
                continue
            if not row.get("connected"):
                continue
            equity = float(row.get("equity_usdt") or row.get("spot_usdt") or 0)
            with self.db.session() as conn:
                self.db.insert_account_snapshot(
                    conn,
                    timestamp=now,
                    balance_usdt=equity,
                    event="venue_equity",
                    run_id="live",
                    wallet="spot",
                    exchange=vid,
                )

    async def _run_gainer_scan_market(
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
                    self.rest.get_spot_tickers_24hr, symbol_status="TRADING"
                )
            else:
                tickers = await asyncio.to_thread(self.rest.get_futures_tickers_24hr)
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
        key_prefix = f"{market.value}:"
        for chg, sym, vol in candidates[:top_n]:
            cool_key = key_prefix + sym
            last = self._gainer_scan_ts.get(cool_key)
            if last and (now - last).total_seconds() < cooldown_min * 60:
                continue
            self._gainer_scan_ts[cool_key] = now
            scanned += 1
            logger.debug(
                "Gainer scan %s: %s +%.1f%% vol=%.1fM",
                market.value,
                sym,
                chg,
                vol / 1e6,
            )
            await self._analyze_symbol(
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

    async def _run_gainer_scan_once(self) -> None:
        cfg = self.config.get("runtime", {}).get("gainer_scan", {})
        if not cfg.get("enabled", True):
            return
        top_n = int(cfg.get("top_n", 20))
        min_vol = float(cfg.get("min_quote_volume_24h", 5_000_000))
        min_chg = float(cfg.get("min_change_24h_pct", 5.0))
        cooldown_min = float(cfg.get("rescan_cooldown_minutes", 30))
        # 现货 + 合约各自扫描，覆盖 EVAA 这类仅有合约的币
        await self._run_gainer_scan_market(
            Market.SPOT,
            top_n=top_n,
            min_vol=min_vol,
            min_chg=min_chg,
            cooldown_min=cooldown_min,
        )
        fut_cfg = cfg.get("futures") or {}
        if fut_cfg.get("enabled", True):
            await self._run_gainer_scan_market(
                Market.USDT_M,
                top_n=int(fut_cfg.get("top_n", top_n)),
                min_vol=float(fut_cfg.get("min_quote_volume_24h", min_vol)),
                min_chg=float(fut_cfg.get("min_change_24h_pct", min_chg)),
                cooldown_min=float(fut_cfg.get("rescan_cooldown_minutes", cooldown_min)),
            )

    async def gainer_scan_loop(self, stop: asyncio.Event) -> None:
        cfg = self.config.get("runtime", {}).get("gainer_scan", {})
        if not cfg.get("enabled", True):
            return
        interval = float(cfg.get("interval_seconds", 900))
        logger.info(
            "24h gainer scan started (spot+futures, every %.0fs, top %s, min vol %.1fM)",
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
            await self._snapshot_venue_equity_once()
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
                await self._snapshot_venue_equity_once()
            except Exception as exc:
                logger.warning("Market quotes refresh error: %s", exc)
            interval = float(self.config.get("runtime", {}).get("market_quotes_refresh_seconds", 15))

    async def _enrich_market_stats_once(self) -> None:
        caps = await asyncio.to_thread(refresh_market_cap_cache)
        top_n = int(self.config.get("runtime", {}).get("market_stats_top_symbols", 150))
        with self.db.session() as conn:
            symbols = self.db.list_market_snapshots_for_stats(
                conn, market="spot", limit=top_n, exchange="binance"
            )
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
                    exchange="binance",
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

        from analysis.daily_report import (
            REPORT_EXCHANGES,
            generate_and_save_daily_reports_all_venues,
            yesterday_shanghai,
        )
        from core.timezone_util import now_shanghai

        async def _catch_up_yesterday() -> None:
            yday = yesterday_shanghai()
            with self.db.session() as conn:
                if all(
                    self.db.has_daily_report(conn, yday, exchange=ex)
                    for ex in REPORT_EXCHANGES
                ):
                    return
            try:
                generate_and_save_daily_reports_all_venues(self.db, yday)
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
                generate_and_save_daily_reports_all_venues(self.db, yday)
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
                    for rec in records:
                        self._notify_trade(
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

        基准 = 现货全权益（USDT+USDC 等稳定币 + 其它币市值）+ 合约权益。
        - 余额为 0 / 读失败不写（避免把月初基准污染成 0）
        - 旧基准未含稳定币时会一次性修正（v2）
        - RESET_EXCHANGE_BASELINE=1 时强制按当前权益重种
        - 无现货快照时才补 exchange_sync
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
        # 配置可覆盖基准（例如 Demo 初始 15000）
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
        existing_spot = 0.0
        existing_fut = 0.0
        if isinstance(existing, dict):
            try:
                existing_eq = float(existing.get("equity") or 0)
            except (TypeError, ValueError):
                existing_eq = 0.0
            try:
                existing_ver = int(existing.get("version") or 0)
            except (TypeError, ValueError):
                existing_ver = 0
            try:
                existing_spot = float(existing.get("spot") or existing.get("spot_usdt") or 0)
            except (TypeError, ValueError):
                existing_spot = 0.0
            try:
                existing_fut = float(existing.get("usdt_m") or 0)
            except (TypeError, ValueError):
                existing_fut = 0.0

        snap = fetch_exchange_total_equity(self.config, rest=self.rest)
        if not snap or float(snap.get("equity") or 0) <= 0:
            # 回退：仅 USDT free + 合约
            try:
                spot = float(self.live_spot.get_balance())
            except Exception as exc:
                logger.warning("Read spot Demo balance failed: %s", exc)
                spot = 0.0
            try:
                fut_equity = float(self.live_futures.get_wallet_equity())
            except Exception:
                try:
                    fut_equity = float(self.live_futures.get_wallet_balance())
                except Exception as exc:
                    logger.warning("Read futures Demo balance failed: %s", exc)
                    fut_equity = 0.0
            total = spot + fut_equity
            if total <= 0:
                logger.warning(
                    "Skip exchange baseline seed: spot=%.2f futures=%.2f (wait for Demo funds)",
                    spot,
                    fut_equity,
                )
                return
            snap = {
                "equity": round(total, 2),
                "spot": round(spot, 2),
                "spot_usdt": round(spot, 2),
                "spot_stables_ex_usdt": 0.0,
                "spot_alts": 0.0,
                "usdt_m": round(fut_equity, 2),
                "includes_stables": False,
                "version": 2,
            }

        spot = float(snap.get("spot") or 0)
        fut_equity = float(snap.get("usdt_m") or 0)
        stables_ex = float(snap.get("spot_stables_ex_usdt") or 0)
        total = float(snap.get("equity") or (spot + fut_equity))

        need_write = force_reset or existing_eq <= 0
        # 旧基准漏了 USDC 等：用「当时记录的 spot(USDT)+合约 + 当前稳定币」修正
        if (
            not need_write
            and existing_ver < 2
            and not bool((existing or {}).get("includes_stables"))
        ):
            corrected = round(
                (existing_spot if existing_spot > 0 else float(snap.get("spot_usdt") or 0))
                + (existing_fut if existing_fut > 0 else fut_equity)
                + stables_ex,
                2,
            )
            if corrected > existing_eq + 0.5:
                total = corrected
                need_write = True
                logger.info(
                    "Correcting exchange baseline %.2f → %.2f (add stables_ex_usdt=%.2f)",
                    existing_eq,
                    corrected,
                    stables_ex,
                )

        if cfg_baseline_f > 0 and (force_reset or existing_eq <= 0 or existing_ver < 2):
            # 显式配置优先作为初始本金
            total = cfg_baseline_f
            need_write = True

        if need_write:
            payload = {
                "equity": round(total, 2),
                "spot": round(spot, 2),
                "spot_usdt": round(float(snap.get("spot_usdt") or 0), 2),
                "spot_stables_ex_usdt": round(stables_ex, 2),
                "spot_alts": round(float(snap.get("spot_alts") or 0), 2),
                "usdt_m": round(fut_equity, 2),
                "includes_stables": True,
                "version": 2,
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
                "Exchange equity baseline set to %.2f U "
                "(spot=%.2f usdt=%.2f stables=%.2f alts=%.2f futures=%.2f)",
                total,
                spot,
                float(snap.get("spot_usdt") or 0),
                stables_ex,
                float(snap.get("spot_alts") or 0),
                fut_equity,
            )

        has_spot_snap = conn.execute(
            """SELECT 1 FROM account_snapshots
               WHERE run_id='live' AND COALESCE(wallet,'spot')='spot' LIMIT 1"""
        ).fetchone()
        if has_spot_snap:
            return

        now = datetime.now(timezone.utc)
        # 快照仍记 USDT 可用；全权益在 baseline payload
        spot_usdt = float(snap.get("spot_usdt") or spot)
        self.db.insert_account_snapshot(
            conn,
            timestamp=now,
            balance_usdt=spot_usdt,
            event="exchange_sync",
            run_id="live",
            delta_usdt=0.0,
            wallet="spot",
        )
        self.db.insert_account_snapshot(
            conn,
            timestamp=now,
            balance_usdt=fut_equity,
            event="exchange_sync",
            run_id="live",
            delta_usdt=0.0,
            wallet="usdt_m",
        )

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
            self.poll_upbit_listings(),
            self.poll_upbit_x_listings(),
            run_health_server(health_port, self.health, stop_event=stop),
            persist_loop(),
            self.position_patrol_loop(stop),
            self.funding_settle_loop(stop),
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
