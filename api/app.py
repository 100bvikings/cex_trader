"""FastAPI Dashboard API + WebSocket。"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from analysis.db import Database
from api.config_schema import STRATEGY_CONFIG_GROUPS, all_schema_keys
from core.timezone_util import shanghai_today
from api.auth import parse_ws_auth, verify_credentials
from api.account import deposit_cash, list_wallets, transfer_wallets, withdraw_cash
from api.chart_analysis import fetch_chart_klines_phase, fetch_chart_payload
from api.proxy_writes import is_write_route, proxy_write_request
from core.chart_cache import configure_chart_cache, get_chart_payload, get_symbol_meta, set_chart_payload, set_symbol_meta
from api.market_quotes import fetch_market_quotes_all, fetch_market_quotes_paged
from api.bootstrap import build_dashboard_bootstrap, build_dashboard_summary
from api.portfolio import (
    build_balance_curve,
    build_portfolio,
    exchange_cash_overrides,
    resolve_mark_prices,
)
from api.exchange_positions import list_exchange_open_positions
from api.positions import (
    close_all_positions_manual,
    close_exchange_position_manual,
    close_position_manual,
    open_futures_manual,
)
from trading.mode_util import is_exchange_execution
from api.reports import fetch_daily_report, fetch_report_dates
from api.serializers import row_to_alert, row_to_trade
from api.strategy_docs import get_strategy_docs, invalidate_strategy_docs_cache
from api.venues import build_venues_balances, build_venues_list
from api.venue_market import get_venue_klines, get_venue_ticker, list_venue_quotes
from api.venue_portfolio import (
    build_venue_holdings,
    build_venue_open_positions,
    load_persisted_venue_spot_basis,
    load_venue_spot_trade_basis,
    save_persisted_venue_spot_basis,
)
from binance.rest_client import BinanceRestClient
from core.config import load_config
from core.config_manager import ConfigManager
from core.market_display import gainer_min_quote_volume_24h
from runtime.event_bus import bus
from trading.fees import spot_fee_rate, unrealized_pnl
from trading.futures_fees import unrealized_pnl_futures

logger = logging.getLogger(__name__)

_config: dict[str, Any] = {}
_db: Database | None = None
_rest: BinanceRestClient | None = None
_monitor_ref: Any = None
_config_manager: ConfigManager | None = None
_read_only: bool = False
_write_proxy_url: str | None = None


def set_monitor(monitor: Any) -> None:
    global _monitor_ref
    _monitor_ref = monitor


def update_runtime_config(cfg: dict[str, Any]) -> None:
    global _config
    _config = cfg
    invalidate_strategy_docs_cache()
    configure_chart_cache(
        chart_ttl=float(cfg.get("runtime", {}).get("chart_cache_seconds", 120)),
    )


def create_app(
    config: dict[str, Any] | None = None,
    *,
    config_manager: ConfigManager | None = None,
    read_only: bool | None = None,
    write_proxy_url: str | None = None,
) -> FastAPI:
    global _config, _db, _rest, _config_manager, _read_only, _write_proxy_url
    _config = config or load_config()
    _config_manager = config_manager
    if _config_manager is not None:
        _config_manager.add_listener(update_runtime_config)
    runtime = _config.get("runtime", {})
    api_mode = str(runtime.get("api_mode", "embedded"))
    _read_only = read_only if read_only is not None else api_mode == "external"
    _write_proxy_url = write_proxy_url or str(runtime.get("monitor_internal_url", "http://monitor:8081"))
    db_path = runtime.get("db_path", "data/trades.db")
    _db = Database(db_path, query_only=_read_only)
    bcfg = _config["binance"]
    _rest = BinanceRestClient(
        bcfg["spot_base_url"], bcfg["futures_base_url"], bcfg.get("request_delay", 0.05)
    )
    configure_chart_cache(
        chart_ttl=float(_config.get("runtime", {}).get("chart_cache_seconds", 120)),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if _rest:
            _rest.close()

    app = FastAPI(title="Binance Pump Monitor API", lifespan=lifespan)

    cors_origins = _config.get("dashboard", {}).get("cors_origins", ["*"])
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if path == "/internal/events" or path in ("/api/health", "/health", "/api/auth/verify") or not path.startswith("/api/"):
            return await call_next(request)
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Basic "):
            import base64

            try:
                decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
                user, _, pwd = decoded.partition(":")
            except Exception:
                user, pwd = "", ""
            if verify_credentials(user, pwd, _config):
                if _read_only and _write_proxy_url and is_write_route(request.method, path):
                    return await proxy_write_request(request, _write_proxy_url)
                return await call_next(request)
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid credentials"},
            headers={"WWW-Authenticate": "Basic"},
        )

    @app.post("/internal/events")
    async def internal_events(request: Request):
        expected = str(_config.get("runtime", {}).get("internal_api_secret") or "")
        if expected:
            secret = request.headers.get("X-Internal-Secret", "")
            if secret != expected:
                raise HTTPException(status_code=403, detail="Forbidden")
        body = await request.json()
        await bus.publish(body)
        return {"ok": True}

    @app.get("/api/health")
    async def api_health():
        from api.bootstrap import trading_mode_label
        from trading.mode_util import trading_mode as resolve_trading_mode

        tmode = resolve_trading_mode(_config)
        label = trading_mode_label(tmode)
        venues = build_venues_list(_config)
        if _monitor_ref:
            payload = dict(_monitor_ref.health())
            payload.setdefault("trading_mode", tmode)
            payload["trading_mode_label"] = label
            payload["venues"] = venues["items"]
            return payload
        mode = "api-readonly" if _read_only else "api-only"
        return {
            "status": "ok",
            "mode": mode,
            "trading_mode": tmode,
            "trading_mode_label": label,
            "venues": venues["items"],
        }

    @app.get("/api/venues")
    async def api_venues():
        """启用中的交易所列表（不含余额，轻量）。新增交易所只需后端 registry。"""
        return build_venues_list(_config)

    @app.get("/api/venues/balances")
    async def api_venues_balances(venue: str | None = Query(None)):
        """各所账户摘要；venue=binance|okx|bitget|all。"""
        return await asyncio.to_thread(
            build_venues_balances, _config, venue=venue
        )

    @app.post("/api/auth/verify")
    async def verify_login(request: Request):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Basic "):
            raise HTTPException(status_code=401, detail="Invalid credentials")
        import base64

        decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
        user, _, pwd = decoded.partition(":")
        if not verify_credentials(user, pwd, _config):
            raise HTTPException(status_code=401, detail="Invalid credentials")
        return {"ok": True}

    @app.get("/api/dashboard/summary")
    async def dashboard_summary():
        assert _db
        return await asyncio.to_thread(
            build_dashboard_summary, _db, _config, rest=_rest, monitor_ref=_monitor_ref
        )

    @app.get("/api/dashboard/bootstrap")
    async def dashboard_bootstrap(
        alerts_limit: int = Query(20, ge=1, le=100),
        trades_limit: int = Query(20, ge=1, le=100),
        venue: str | None = Query(None),
    ):
        assert _db
        venue_id = (venue or "all").strip().lower()

        def _load() -> dict[str, Any]:
            exchange_filter = None if venue_id in ("all", "") else venue_id
            data = build_dashboard_bootstrap(
                _db,
                _config,
                rest=_rest,
                monitor_ref=_monitor_ref,
                alerts_limit=alerts_limit,
                trades_limit=trades_limit,
                exchange=exchange_filter,
            )
            # 按所覆盖 summary 资产 + 过滤 alerts/trades
            with _db.session() as conn:
                if exchange_filter:
                    data["alerts"] = {
                        "items": [
                            row_to_alert(r)
                            for r in _db.get_recent_alerts(
                                conn,
                                limit=alerts_limit,
                                exchange=exchange_filter,
                            )
                        ],
                        "total": _db.count_alerts(conn, exchange=exchange_filter),
                    }
                    data["trades"] = {
                        "items": [
                            row_to_trade(r)
                            for r in _db.get_trades(
                                conn,
                                limit=trades_limit,
                                exchange=exchange_filter,
                            )
                        ],
                        "total": _db.count_trades(conn, exchange=exchange_filter),
                    }
            # 资产：用 portfolio 按所
            bal = build_venues_balances(
                _config, venue=None if venue_id == "all" else venue_id
            )
            if venue_id == "all":
                agg = bal.get("aggregate") or {}
                if agg.get("equity_usdt") is not None:
                    data["summary"]["balance"] = float(agg["equity_usdt"])
                data["summary"]["venues"] = bal.get("items") or []
                data["summary"]["venues_aggregate"] = agg
            elif venue_id != "binance":
                items = bal.get("items") or []
                row = items[0] if items else {}
                data["summary"]["balance"] = float(row.get("equity_usdt") or 0)
                data["summary"]["cash_usdt"] = float(row.get("spot_usdt") or 0)
                data["summary"]["futures_equity_usdt"] = float(
                    row.get("futures_usdt") or 0
                )
                # 非币安：总盈亏% 仍按币安权益基准；持仓数用所内余额合成，避免总览一直显示 0/—
                data["summary"]["total_pnl_pct"] = None
                try:
                    hold = build_venue_holdings(
                        _config, venue=venue_id, account_row=row
                    )
                    data["summary"]["open_positions"] = int(
                        hold.get("open_positions") or 0
                    )
                    data["summary"]["positions_value_usdt"] = hold.get(
                        "positions_value_usdt"
                    )
                except Exception as exc:
                    logger.info("venue open_positions summary skipped: %s", exc)
                    data["summary"]["open_positions"] = 0
                data["summary"]["open_futures_positions"] = 0
                data["summary"]["remaining_slots"] = None
            data["summary"]["venue"] = venue_id
            return data

        return await asyncio.to_thread(_load)

    @app.get("/api/portfolio")
    async def portfolio(venue: str | None = Query(None)):
        """venue=all|binance|okx|…；非币安所返回该所账户摘要，币安/默认走原 portfolio。"""
        assert _db
        venue_id = (venue or "binance").strip().lower()

        def _load() -> dict[str, Any]:
            if venue_id and venue_id not in ("binance", "all", ""):
                bal = build_venues_balances(_config, venue=venue_id)
                items = bal.get("items") or []
                row = items[0] if items else {}
                return build_venue_holdings(_config, venue=venue_id, account_row=row)

            initial = float(
                _config.get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
            )
            spot_ov, fut_ov = exchange_cash_overrides(_monitor_ref, _config)
            with _db.session() as conn:
                data = build_portfolio(
                    conn,
                    rest=_rest,
                    run_id="live",
                    initial_balance=initial,
                    config=_config,
                    spot_cash_override=spot_ov,
                    futures_cash_override=fut_ov,
                )
            data["venue"] = "binance" if venue_id != "all" else "all"
            if venue_id == "all":
                multi = build_venues_balances(_config, venue=None)
                data["venues"] = multi.get("items") or []
                agg = multi.get("aggregate") or {}
                data["venues_aggregate"] = agg
                # 「全部」总资产 = 各所合计（与单所视图隔离）
                if agg.get("equity_usdt") is not None:
                    data["total_usdt"] = float(agg["equity_usdt"])
                if agg.get("spot_usdt") is not None:
                    data["cash_usdt"] = float(agg["spot_usdt"])
                    data["spot_equity_usdt"] = float(agg["spot_usdt"])
                if agg.get("futures_usdt") is not None:
                    data["futures_equity_usdt"] = float(agg["futures_usdt"])
            return data

        return await asyncio.to_thread(_load)

    @app.get("/api/alerts")
    async def list_alerts(
        limit: int = Query(10, le=100),
        offset: int = Query(0, ge=0),
        level: str | None = None,
        symbol: str | None = None,
        venue: str | None = Query(None),
    ):
        assert _db
        exchange_filter = (venue or "").strip().lower() or None
        if exchange_filter in ("all", ""):
            exchange_filter = None
        with _db.session() as conn:
            total = _db.count_alerts(
                conn, level=level, symbol=symbol, exchange=exchange_filter
            )
            rows = _db.get_recent_alerts(
                conn,
                limit=limit,
                offset=offset,
                level=level,
                symbol=symbol,
                exchange=exchange_filter,
            )
        return {"items": [row_to_alert(r) for r in rows], "total": total}

    def _venue_spot_positions(venue_id: str) -> list[dict[str, Any]]:
        """OKX/Bitget：用账户非稳定币余额合成现货持仓（不含现金）。"""
        bal = build_venues_balances(_config, venue=venue_id)
        items = bal.get("items") or []
        row = items[0] if items else {}
        with _db.session() as conn:
            trade_basis = load_venue_spot_trade_basis(conn, venue=venue_id)
            persisted = load_persisted_venue_spot_basis(conn, venue_id)
        if venue_id == "okx":
            try:
                from exchanges.factory import build_trading_clients
                from exchanges.okx_costs import fetch_okx_spot_fill_basis
                from exchanges.types import ExchangeId

                okx = build_trading_clients(_config).get(ExchangeId.OKX)
                if okx is not None:
                    fill_basis = fetch_okx_spot_fill_basis(okx)
                    trade_basis = {**trade_basis, **fill_basis}
            except Exception as exc:
                logger.info("OKX fill basis skipped: %s", exc)
        positions = build_venue_open_positions(
            _config,
            venue=venue_id,
            account_row=row,
            trade_basis=trade_basis,
            persisted_basis=persisted,
        )
        try:
            with _db.session() as conn:
                save_persisted_venue_spot_basis(conn, venue_id, persisted)
        except Exception as exc:
            logger.info("persist venue spot basis skipped: %s", exc)
        return positions

    @app.get("/api/positions/open")
    async def open_positions(
        market: str | None = Query(None),
        venue: str | None = Query(None),
    ):
        assert _db
        market_filter = market if market in ("spot", "usdt_m") else None
        venue_id = (venue or "all").strip().lower()

        def _load() -> list[dict[str, Any]]:
            # 非币安：用账户非稳定币余额合成持仓视图（不含 USD/USDT 等现金）
            if venue_id and venue_id not in ("all", "binance", ""):
                positions = _venue_spot_positions(venue_id)
                if market_filter == "usdt_m":
                    return [p for p in positions if str(p.get("market") or "") == "usdt_m"]
                if market_filter == "spot":
                    return [
                        p
                        for p in positions
                        if str(p.get("market") or "spot") == "spot"
                    ]
                return positions
            with _db.session() as conn:
                exchange_filter = None if venue_id in ("all", "") else venue_id
                if is_exchange_execution(_config) and (
                    exchange_filter is None or exchange_filter == "binance"
                ):
                    positions = list_exchange_open_positions(
                        conn,
                        rest=_rest,
                        config=_config,
                        market=market_filter,
                        run_id="live",
                    )
                    for p in positions:
                        p.setdefault("exchange", "binance")
                    if exchange_filter == "binance":
                        positions = [
                            p
                            for p in positions
                            if str(p.get("exchange") or "binance").lower() == "binance"
                        ]
                    # 「全部」：附带 OKX/Bitget 所内现货持仓，避免只看见币安
                    if venue_id in ("all", "") and market_filter != "usdt_m":
                        for vid in ("okx", "bitget"):
                            try:
                                extra = _venue_spot_positions(vid)
                            except Exception as exc:
                                logger.info("venue positions %s skipped: %s", vid, exc)
                                continue
                            if market_filter == "spot":
                                extra = [
                                    p
                                    for p in extra
                                    if str(p.get("market") or "spot") == "spot"
                                ]
                            positions.extend(extra)
                    return positions
                rows = _db.get_open_positions(
                    conn,
                    run_id="live",
                    market=market_filter,
                    exchange=exchange_filter,
                )
                positions = [dict(r) for r in rows]
                for p in positions:
                    p.setdefault("exchange", p.get("exchange") or "binance")
                fee_rate = spot_fee_rate(_config)
                by_market: dict[str, list[dict[str, Any]]] = {"spot": [], "usdt_m": []}
                for p in positions:
                    mkt = str(p.get("market") or "spot")
                    by_market.setdefault(mkt, []).append(p)

                for mkt, group in by_market.items():
                    if not group:
                        continue
                    symbols = sorted({p["symbol"] for p in group})
                    fallbacks = {p["symbol"]: float(p["entry_price"]) for p in group}
                    mark_prices = resolve_mark_prices(
                        conn,
                        symbols,
                        _rest,
                        fallbacks,
                        market=mkt if mkt in ("spot", "usdt_m") else "spot",
                    )
                    for p in group:
                        price = mark_prices.get(p["symbol"], float(p["entry_price"]))
                        qty = float(p["quantity"])
                        if mkt == "usdt_m":
                            side = str(p.get("position_side") or "LONG").upper()
                            if side not in ("LONG", "SHORT"):
                                side = "LONG"
                            pnl_usdt, pnl_pct = unrealized_pnl_futures(
                                side=side,  # type: ignore[arg-type]
                                entry_price=float(p["entry_price"]),
                                mark_price=price,
                                quantity=qty,
                            )
                            value = abs(qty * price)
                        else:
                            entry = float(p["entry_cost_usdt"])
                            pnl_usdt, pnl_pct = unrealized_pnl(entry, qty, price, fee_rate)
                            value = qty * price
                        p["mark_price"] = price
                        p["value_usdt"] = round(value, 2)
                        p["pnl_usdt"] = round(pnl_usdt, 2)
                        p["pnl_pct"] = round(pnl_pct, 2)
                if venue_id in ("all", "") and market_filter != "usdt_m":
                    for vid in ("okx", "bitget"):
                        try:
                            extra = _venue_spot_positions(vid)
                        except Exception as exc:
                            logger.info("venue positions %s skipped: %s", vid, exc)
                            continue
                        if market_filter == "spot":
                            extra = [
                                p
                                for p in extra
                                if str(p.get("market") or "spot") == "spot"
                            ]
                        positions.extend(extra)
                return positions

        return await asyncio.to_thread(_load)

    @app.post("/api/positions/close-exchange")
    async def close_exchange_position(request: Request):
        """按交易所 symbol 平仓（总览/持仓以交易所为准时使用）。"""
        assert _db and _rest
        body = await request.json()
        market = str(body.get("market", "spot")).lower()
        symbol = str(body.get("symbol", "")).upper().strip()
        position_side = body.get("position_side")
        pct = float(body.get("pct", 100))
        venue = str(body.get("venue") or body.get("exchange") or "binance").lower()
        if venue not in ("binance", "all", ""):
            raise HTTPException(
                status_code=400,
                detail=f"close on {venue} not wired yet; use Binance for now",
            )
        if market not in ("spot", "usdt_m") or not symbol:
            raise HTTPException(status_code=400, detail="market and symbol required")
        if pct <= 0 or pct > 100:
            raise HTTPException(status_code=400, detail="pct must be 1–100")
        try:
            return close_exchange_position_manual(
                _db,
                _rest,
                _monitor_ref,
                market=market,
                symbol=symbol,
                position_side=str(position_side) if position_side else None,
                pct=pct,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/positions/{position_id}/close")
    async def close_position(position_id: int, request: Request):
        assert _db and _rest
        body = await request.json()
        price_mode = str(body.get("price_mode", "market"))
        price = body.get("price")
        pct = float(body.get("pct", 100))
        if price_mode not in ("market", "limit"):
            raise HTTPException(status_code=400, detail="price_mode must be market or limit")
        if pct <= 0 or pct > 100:
            raise HTTPException(status_code=400, detail="pct must be 1–100")
        if price_mode == "limit" and (price is None or float(price) <= 0):
            raise HTTPException(status_code=400, detail="price required for limit mode")
        # 交易所合成负 id：改走 symbol 平仓
        if int(position_id) < 0:
            symbol = str(body.get("symbol") or "").upper().strip()
            market = str(body.get("market") or "spot").lower()
            if not symbol:
                raise HTTPException(
                    status_code=400, detail="symbol required for exchange-only position"
                )
            try:
                return close_exchange_position_manual(
                    _db,
                    _rest,
                    _monitor_ref,
                    market=market,
                    symbol=symbol,
                    position_side=body.get("position_side"),
                    pct=pct,
                )
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            return close_position_manual(
                _db,
                _rest,
                _monitor_ref,
                position_id=position_id,
                price_mode=price_mode,
                price=float(price) if price is not None else None,
                pct=pct,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/positions/close-all")
    async def close_all_positions(request: Request):
        assert _db and _rest
        try:
            body = await request.json()
        except Exception:
            body = {}
        market = str((body or {}).get("market", "spot")).lower()
        venue = str((body or {}).get("venue") or (body or {}).get("exchange") or "binance").lower()
        if venue not in ("binance", "all", ""):
            raise HTTPException(
                status_code=400,
                detail=f"close-all on {venue} not wired yet; use Binance for now",
            )
        if market not in ("spot", "usdt_m"):
            raise HTTPException(status_code=400, detail="market must be spot or usdt_m")
        try:
            return close_all_positions_manual(_db, _rest, _monitor_ref, market=market)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/futures/open")
    async def futures_open(request: Request):
        assert _db and _rest
        body = await request.json()
        symbol = str(body.get("symbol", "")).upper().strip()
        side = str(body.get("side", "")).upper().strip()
        margin = body.get("margin_usdt")
        leverage = body.get("leverage")
        price_mode = str(body.get("price_mode", "market"))
        price = body.get("price")
        if not symbol or side not in ("LONG", "SHORT"):
            raise HTTPException(status_code=400, detail="symbol and side(LONG|SHORT) required")
        try:
            return open_futures_manual(
                _db,
                _rest,
                _monitor_ref,
                symbol=symbol,
                side=side,
                margin_usdt=float(margin) if margin is not None else None,
                leverage=int(leverage) if leverage is not None else None,
                price_mode=price_mode,
                price=float(price) if price is not None else None,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/account/deposit")
    async def account_deposit(request: Request):
        assert _db
        body = await request.json()
        amount = float(body.get("amount", 0))
        if amount <= 0:
            raise HTTPException(status_code=400, detail="amount must be positive")
        try:
            return deposit_cash(_db, _monitor_ref, amount=amount)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/account/withdraw")
    async def account_withdraw(request: Request):
        assert _db
        body = await request.json()
        amount = float(body.get("amount", 0))
        if amount <= 0:
            raise HTTPException(status_code=400, detail="amount must be positive")
        try:
            return withdraw_cash(_db, _monitor_ref, amount=amount)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/account/wallets")
    async def account_wallets():
        try:
            return list_wallets(_monitor_ref, _config)
        except RuntimeError:
            # 只读 API 进程：优先交易所余额，否则本地快照
            assert _db
            initial = float(
                _config.get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
            )

            def _load() -> dict[str, Any]:
                spot_ov, fut_ov = exchange_cash_overrides(_monitor_ref, _config)
                with _db.session() as conn:
                    port = build_portfolio(
                        conn,
                        rest=_rest,
                        run_id="live",
                        initial_balance=initial,
                        config=_config,
                        spot_cash_override=spot_ov,
                        futures_cash_override=fut_ov,
                    )
                return {
                    "ok": True,
                    "wallets": port.get("wallets", {"spot": port["cash_usdt"], "usdt_m": 0.0}),
                    "cash_usdt": port["cash_usdt"],
                }

            return await asyncio.to_thread(_load)

    @app.post("/api/account/transfer")
    async def account_transfer(request: Request):
        assert _db
        body = await request.json()
        from_wallet = str(body.get("from_wallet", "")).lower()
        to_wallet = str(body.get("to_wallet", "")).lower()
        amount = float(body.get("amount", 0))
        if from_wallet not in ("spot", "usdt_m") or to_wallet not in ("spot", "usdt_m"):
            raise HTTPException(status_code=400, detail="wallets must be spot or usdt_m")
        if amount <= 0:
            raise HTTPException(status_code=400, detail="amount must be positive")
        try:
            return transfer_wallets(
                _db,
                _monitor_ref,
                from_wallet=from_wallet,
                to_wallet=to_wallet,
                amount=amount,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/trades")
    async def list_trades(
        symbol: str | None = None,
        market: str | None = Query(None),
        venue: str | None = Query(None),
        limit: int = Query(10, le=100),
        offset: int = Query(0, ge=0),
    ):
        assert _db
        market_filter = market if market in ("spot", "usdt_m") else None
        exchange_filter = (venue or "").strip().lower() or None
        if exchange_filter in ("all", ""):
            exchange_filter = None
        with _db.session() as conn:
            total = _db.count_trades(
                conn, symbol=symbol, market=market_filter, exchange=exchange_filter
            )
            rows = _db.get_trades(
                conn,
                symbol=symbol,
                market=market_filter,
                exchange=exchange_filter,
                limit=limit,
                offset=offset,
            )
        items = []
        for r in rows:
            d = row_to_trade(r)
            if "exchange" not in d or not d.get("exchange"):
                d["exchange"] = "binance"
            items.append(d)
        return {"items": items, "total": total}

    @app.get("/api/reports/dates")
    async def report_dates(
        limit: int = Query(30, le=100),
        offset: int = Query(0, ge=0),
        venue: str | None = Query(None),
    ):
        assert _db
        return fetch_report_dates(
            _db, limit=limit, offset=offset, exchange=venue
        )

    @app.get("/api/reports/daily")
    async def daily_report(
        date: str | None = Query(None),
        limit: int = Query(10, le=100),
        offset: int = Query(0, ge=0),
        venue: str | None = Query(None),
    ):
        assert _db
        report_date = date or shanghai_today()
        return fetch_daily_report(
            _db, report_date, limit=limit, offset=offset, exchange=venue
        )

    @app.get("/api/strategy/docs")
    async def strategy_docs():
        aggressive = bool(_monitor_ref and getattr(_monitor_ref, "aggressive", False))
        return await asyncio.to_thread(get_strategy_docs, _config, aggressive=aggressive)

    @app.get("/api/strategy/config")
    async def strategy_config_get():
        if not _config_manager:
            raise HTTPException(status_code=503, detail="Config manager unavailable")
        aggressive = bool(_monitor_ref and getattr(_monitor_ref, "aggressive", False))
        values = _config_manager.get_values_for_schema(all_schema_keys())
        return {
            "groups": STRATEGY_CONFIG_GROUPS,
            "values": values,
            "aggressive_mode": aggressive,
            "config_path": str(_config_manager.path),
            "last_reload_at": _config_manager.last_reload_at,
        }

    @app.patch("/api/strategy/config")
    async def strategy_config_patch(request: Request):
        if not _config_manager:
            raise HTTPException(status_code=503, detail="Config manager unavailable")
        body = await request.json()
        updates = body.get("updates")
        if not isinstance(updates, list) or not updates:
            raise HTTPException(status_code=400, detail="updates required")

        allowed = set(all_schema_keys())
        schema_by_key = {
            f["key"]: f
            for g in STRATEGY_CONFIG_GROUPS
            for f in g["fields"]
        }
        normalized: list[dict[str, Any]] = []
        for item in updates:
            if not isinstance(item, dict) or "key" not in item or "value" not in item:
                raise HTTPException(status_code=400, detail="each update needs key and value")
            key = str(item["key"])
            if key not in allowed:
                raise HTTPException(status_code=400, detail=f"key not editable: {key}")
            value = item["value"]
            field = schema_by_key[key]
            ftype = field.get("type", "number")
            if ftype == "number":
                value = float(value)
                if "min" in field and value < field["min"]:
                    raise HTTPException(status_code=400, detail=f"{key} below min")
                if "max" in field and value > field["max"]:
                    raise HTTPException(status_code=400, detail=f"{key} above max")
            elif ftype == "boolean":
                value = bool(value)
            else:
                value = str(value)
            normalized.append({"key": key, "value": value})

        effective = _config_manager.save_updates(normalized)
        return {
            "ok": True,
            "last_reload_at": _config_manager.last_reload_at,
            "values": _config_manager.get_values_for_schema(all_schema_keys()),
        }

    @app.get("/api/balance-curve")
    async def balance_curve(
        limit: int = Query(500, le=2000),
        venue: str | None = Query(None),
    ):
        assert _db
        initial = float(
            _config.get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
        )
        venue_id = (venue or "binance").strip().lower()

        def _load() -> list[dict[str, Any]]:
            ex = None if venue_id in ("all", "") else venue_id
            with _db.session() as conn:
                rows = _db.get_balance_curve(
                    conn, run_id="live", limit=limit, exchange=ex or "binance"
                )
            if rows:
                return [
                    {
                        "timestamp": r["timestamp"],
                        "balance": float(r["balance_usdt"]),
                        "event": r["event"],
                        "exchange": (r["exchange"] if "exchange" in r.keys() else ex)
                        or "binance",
                    }
                    for r in rows
                ]
            # 无历史点：币安走原曲线构建；其它所用当前权益单点
            if venue_id in ("binance", "all", ""):
                with _db.session() as conn:
                    curve = build_balance_curve(
                        conn,
                        rest=_rest,
                        run_id="live",
                        limit=limit,
                        initial_balance=initial,
                        config=_config,
                    )
                for p in curve:
                    p.setdefault("exchange", "binance")
                return curve
            bal = build_venues_balances(_config, venue=venue_id)
            items = bal.get("items") or []
            row = items[0] if items else {}
            eq = float(row.get("equity_usdt") or row.get("spot_usdt") or 0)
            from datetime import datetime, timezone

            return [
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "balance": round(eq, 2),
                    "event": "venue_equity",
                    "exchange": venue_id,
                }
            ]

        return await asyncio.to_thread(_load)

    @app.get("/api/market/hot")
    async def hot_market(
        limit: int = Query(30, le=100),
        venue: str | None = Query(None),
    ):
        assert _db
        venue_id = (venue or "binance").strip().lower()
        min_vol = gainer_min_quote_volume_24h(_config)
        min_vol = min_vol if min_vol > 0 else None

        def _load() -> list[dict[str, Any]]:
            ex = "binance" if venue_id in ("all", "") else venue_id
            with _db.session() as conn:
                rows = _db.get_market_snapshots(
                    conn,
                    limit=limit,
                    order_by="change_24h_pct",
                    market="spot",
                    min_quote_volume_24h=min_vol,
                    exchange=ex,
                )
            if rows:
                out = [dict(r) for r in rows]
                for r in out:
                    r.setdefault("exchange", ex)
                return out
            # 落库尚空：非币安回退 live REST
            if ex != "binance":
                page = list_venue_quotes(
                    _config,
                    venue=ex,
                    market="spot",
                    order_by="change_24h_pct",
                    order_dir="desc",
                    limit=limit,
                    offset=0,
                    min_quote_volume_24h=min_vol,
                )
                return page["items"]
            return []

        return await asyncio.to_thread(_load)

    @app.get("/api/market/quotes")
    async def market_quotes(
        market: str = Query("spot"),
        order_by: str = Query("change_5m_pct"),
        order_dir: str = Query("desc"),
        tab: str = Query("all"),
        limit: int | None = Query(None, ge=1, le=200),
        offset: int = Query(0, ge=0),
        q: str = Query(""),
        venue: str | None = Query(None),
    ):
        assert _db
        venue_id = (venue or "binance").strip().lower()
        min_vol = gainer_min_quote_volume_24h(_config) if order_by == "change_24h_pct" else None
        if min_vol is not None and min_vol <= 0:
            min_vol = None

        def _load() -> Any:
            ex = "binance" if venue_id in ("all", "") else venue_id
            mkt = market if market in ("spot", "usdt_m") else "spot"
            if limit is not None:
                page = fetch_market_quotes_paged(
                    _db,
                    market=mkt,
                    tab=tab if ex == "binance" else "all",
                    order_by=order_by if ex == "binance" or order_by != "change_5m_pct" else "change_24h_pct",
                    order_dir=order_dir,
                    limit=limit,
                    offset=offset,
                    search=q,
                    min_quote_volume_24h=min_vol,
                    exchange=ex,
                )
                if page.get("total", 0) > 0 or ex == "binance":
                    return page
                # 落库空：live 兜底
                return list_venue_quotes(
                    _config,
                    venue=ex,
                    market=mkt,
                    search=q,
                    order_by=order_by if order_by != "change_5m_pct" else "change_24h_pct",
                    order_dir=order_dir,
                    limit=limit,
                    offset=offset,
                    min_quote_volume_24h=min_vol,
                )
            items = fetch_market_quotes_all(
                _db,
                market=mkt,
                order_by=order_by,
                min_quote_volume_24h=min_vol,
                exchange=ex,
            )
            if items or ex == "binance":
                return items
            return list_venue_quotes(
                _config,
                venue=ex,
                market=mkt,
                order_by=order_by if order_by != "change_5m_pct" else "change_24h_pct",
                order_dir="desc",
                limit=200,
                offset=0,
                min_quote_volume_24h=min_vol,
            )["items"]

        return await asyncio.to_thread(_load)

    @app.get("/api/chart/{symbol}")
    async def chart_analysis(
        symbol: str,
        interval: str = "5m",
        market: str = "spot",
        limit: int = Query(200, le=500),
        phase: str = Query("full", pattern="^(klines|full)$"),
        venue: str | None = Query(None),
    ):
        assert _db
        sym = symbol.upper()
        venue_id = (venue or "binance").strip().lower()
        cache_key = (sym, interval, market, limit, phase, venue_id)
        cached = get_chart_payload(cache_key)
        if cached is not None:
            return cached

        def _klines_payload() -> dict[str, Any]:
            if venue_id in ("binance", "all", "") and _rest is not None:
                return fetch_chart_klines_phase(
                    _rest, sym, interval=interval, market=market, limit=limit
                )
            raw = get_venue_klines(
                _config,
                venue=venue_id,
                symbol=sym,
                interval=interval,
                market=market,
                limit=limit,
            )
            candles = [
                {
                    "time": int(k[0]) // 1000,
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                }
                for k in raw
            ]
            return {"symbol": sym, "interval": interval, "market": market, "klines": candles, "venue": venue_id}

        if phase == "klines":
            payload = await asyncio.to_thread(_klines_payload)
            set_chart_payload(cache_key, payload)
            return payload

        exchange_filter = None if venue_id in ("all", "") else venue_id
        meta_key = f"{sym}:{venue_id}"
        meta = get_symbol_meta(meta_key)
        if meta is not None:
            alerts = meta["alerts"]
            trades = meta["trades"]
        else:
            with _db.session() as conn:
                alert_rows = _db.get_recent_alerts(
                    conn, symbol=sym, limit=30, exchange=exchange_filter
                )
                alerts = [dict(r) for r in alert_rows]
                trade_rows = _db.get_trades(
                    conn, symbol=sym, limit=50, exchange=exchange_filter
                )
                trades = [dict(r) for r in trade_rows]
            set_symbol_meta(meta_key, {"alerts": alerts, "trades": trades})

        if venue_id in ("binance", "all", "") and _rest is not None:
            payload = await asyncio.to_thread(
                fetch_chart_payload,
                _rest,
                _config,
                sym,
                interval=interval,
                market=market,
                limit=limit,
                alerts=alerts,
                trades=trades,
            )
        else:
            kpart = await asyncio.to_thread(_klines_payload)
            payload = {
                **kpart,
                "alerts": alerts,
                "trades": trades,
                "venue": venue_id,
            }
        set_chart_payload(cache_key, payload)
        return payload

    @app.get("/api/klines/{symbol}")
    async def klines_proxy(
        symbol: str,
        interval: str = "5m",
        market: str = "spot",
        limit: int = Query(200, le=1000),
        venue: str | None = Query(None),
    ):
        venue_id = (venue or "binance").strip().lower()

        def _load() -> list[dict[str, Any]]:
            if venue_id in ("binance", "all", "") and _rest is not None:
                from core.klines_cache import get_cached_klines

                raw = get_cached_klines(
                    _rest, symbol.upper(), interval, market=market, limit=limit
                )
            else:
                raw = get_venue_klines(
                    _config,
                    venue=venue_id,
                    symbol=symbol.upper(),
                    interval=interval,
                    market=market,
                    limit=limit,
                )
            return [
                {
                    "time": int(k[0]) // 1000,
                    "open": float(k[1]),
                    "high": float(k[2]),
                    "low": float(k[3]),
                    "close": float(k[4]),
                    "volume": float(k[5]),
                }
                for k in raw
            ]

        return await asyncio.to_thread(_load)

    @app.get("/api/symbols/{symbol}/ticker")
    async def symbol_ticker(symbol: str, venue: str | None = Query(None)):
        sym = symbol.upper()
        venue_id = (venue or "binance").strip().lower()

        def _fetch() -> dict[str, Any]:
            if venue_id in ("binance", "all", "") and _rest is not None:
                t = _rest.get_spot_ticker_24hr(sym)
                return {
                    "symbol": sym,
                    "price": float(t["lastPrice"]),
                    "change_24h_pct": float(t["priceChangePercent"]),
                    "high_24h": float(t["highPrice"]),
                    "low_24h": float(t["lowPrice"]),
                    "quote_volume_24h": float(t["quoteVolume"]),
                    "exchange": "binance",
                }
            row = get_venue_ticker(
                _config, venue=venue_id, symbol=sym, market="spot"
            )
            if not row:
                raise RuntimeError("ticker not found")
            return row

        try:
            return await asyncio.to_thread(_fetch)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Ticker fetch failed: {exc}") from exc

    @app.get("/api/symbols/{symbol}")
    async def symbol_detail(symbol: str, venue: str | None = Query(None)):
        assert _db
        sym = symbol.upper()
        venue_id = (venue or "all").strip().lower()
        exchange_filter = None if venue_id in ("all", "") else venue_id
        with _db.session() as conn:
            alerts = _db.get_recent_alerts(
                conn, symbol=sym, limit=20, exchange=exchange_filter
            )
            trades = _db.get_trades(
                conn, symbol=sym, limit=20, exchange=exchange_filter
            )
            snap_ex = "binance" if venue_id in ("all", "") else venue_id
            snap = conn.execute(
                "SELECT * FROM market_snapshots WHERE symbol=? AND exchange=? LIMIT 1",
                (sym, snap_ex),
            ).fetchone()
        ticker = None
        if not snap and venue_id not in ("binance", "all", ""):
            ticker = get_venue_ticker(
                _config, venue=venue_id, symbol=sym, market="spot"
            )
        return {
            "symbol": sym,
            "venue": venue_id,
            "snapshot": dict(snap) if snap else ticker,
            "alerts": [row_to_alert(a) for a in alerts],
            "trades": [dict(t) for t in trades],
        }

    @app.websocket("/ws/alerts")
    async def ws_alerts(websocket: WebSocket, auth: str | None = Query(None)):
        if not parse_ws_auth(auth, _config):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        queue = bus.subscribe()
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    await websocket.send_json(event)
                except asyncio.TimeoutError:
                    await websocket.send_json({"type": "ping"})
        except WebSocketDisconnect:
            pass
        finally:
            bus.unsubscribe(queue)

    return app
