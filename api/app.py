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
from core.timezone_util import shanghai_today, sqlite_shanghai_date
from api.auth import parse_ws_auth, verify_credentials
from api.account import deposit_cash, withdraw_cash
from api.chart_analysis import fetch_chart_payload
from core.chart_cache import get_chart_payload, get_symbol_meta, set_chart_payload, set_symbol_meta
from api.market_quotes import fetch_market_quotes_all, fetch_market_quotes_paged
from api.portfolio import build_balance_curve, build_month_stats, build_portfolio, resolve_mark_prices
from api.positions import close_all_positions_manual, close_position_manual
from api.reports import fetch_daily_report, fetch_report_dates
from api.serializers import row_to_alert, row_to_trade
from api.strategy_docs import build_strategy_docs, effective_config
from binance.rest_client import BinanceRestClient
from core.config import load_config
from core.config_manager import ConfigManager
from runtime.event_bus import bus
from trading.fees import spot_fee_rate, unrealized_pnl

logger = logging.getLogger(__name__)

_config: dict[str, Any] = {}
_db: Database | None = None
_rest: BinanceRestClient | None = None
_monitor_ref: Any = None
_config_manager: ConfigManager | None = None


def set_monitor(monitor: Any) -> None:
    global _monitor_ref
    _monitor_ref = monitor


def update_runtime_config(cfg: dict[str, Any]) -> None:
    global _config
    _config = cfg


def create_app(
    config: dict[str, Any] | None = None,
    *,
    config_manager: ConfigManager | None = None,
) -> FastAPI:
    global _config, _db, _rest, _config_manager
    _config = config or load_config()
    _config_manager = config_manager
    if _config_manager is not None:
        _config_manager.add_listener(update_runtime_config)
    db_path = _config.get("runtime", {}).get("db_path", "data/trades.db")
    _db = Database(db_path)
    bcfg = _config["binance"]
    _rest = BinanceRestClient(
        bcfg["spot_base_url"], bcfg["futures_base_url"], bcfg.get("request_delay", 0.05)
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
        if path in ("/api/health", "/health", "/api/auth/verify") or not path.startswith("/api/"):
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
                return await call_next(request)
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid credentials"},
            headers={"WWW-Authenticate": "Basic"},
        )

    @app.get("/api/health")
    async def api_health():
        if _monitor_ref:
            return _monitor_ref.health()
        return {"status": "ok", "mode": "api-only"}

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
        initial = float(
            _config.get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
        )
        with _db.session() as conn:
            today = shanghai_today()
            date_expr = sqlite_shanghai_date("signal_time")
            alerts_today = conn.execute(
                f"""SELECT COUNT(*) as n FROM alert_log
                   WHERE {date_expr} = ?""",
                (today,),
            ).fetchone()["n"]
            cur = conn.execute(
                """SELECT COUNT(*) as n, AVG(pnl_pct) as avg_pnl,
                          SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) as wins
                   FROM trade_records WHERE mode='paper' AND side='sell'"""
            )
            row = cur.fetchone()
            sells = row["n"] or 0
            wins = row["wins"] or 0
            win_rate = wins / sells * 100 if sells else 0
            portfolio = build_portfolio(
                conn, rest=_rest, run_id="live", initial_balance=initial, config=_config
            )
            month = build_month_stats(
                conn,
                current_total=portfolio["total_usdt"],
                run_id="live",
                initial_balance=initial,
                rest=_rest,
                config=_config,
            )
            net_cash_adj = _db.sum_cash_adjustments(conn, run_id="live")

        health = _monitor_ref.health() if _monitor_ref else {}
        aggressive = bool(_monitor_ref and getattr(_monitor_ref, "aggressive", False))
        cfg = effective_config(_config, aggressive=aggressive)
        trading = cfg.get("trading", {})
        paper_cfg = trading.get("paper", {})
        max_open = int(trading.get("max_open_positions", paper_cfg.get("max_open_positions", 10)))
        open_count = portfolio["open_positions"]
        total = portfolio["total_usdt"]
        trading_pnl_usdt = total - initial - net_cash_adj
        total_pnl_pct = (trading_pnl_usdt / initial * 100) if initial > 0 else 0.0
        return {
            "balance": total,
            "cash_usdt": portfolio["cash_usdt"],
            "positions_value_usdt": portfolio["positions_value_usdt"],
            "holdings": portfolio["holdings"],
            "open_positions": open_count,
            "max_open_positions": max_open,
            "remaining_slots": max(0, max_open - open_count),
            "alerts_today": alerts_today,
            "win_rate": round(win_rate, 1) if sells else None,
            "closed_wins": wins if sells else None,
            "avg_pnl_pct": round(row["avg_pnl"], 2) if sells and row["avg_pnl"] is not None else None,
            "total_pnl_pct": round(total_pnl_pct, 2),
            "net_cash_adjustments": round(net_cash_adj, 2),
            "trading_pnl_usdt": round(trading_pnl_usdt, 2),
            "closed_trades": sells,
            "month": month,
            "monitor": health,
        }

    @app.get("/api/portfolio")
    async def portfolio():
        assert _db
        initial = float(
            _config.get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
        )
        with _db.session() as conn:
            return build_portfolio(
                conn, rest=_rest, run_id="live", initial_balance=initial, config=_config
            )

    @app.get("/api/alerts")
    async def list_alerts(
        limit: int = Query(10, le=100),
        offset: int = Query(0, ge=0),
        level: str | None = None,
        symbol: str | None = None,
    ):
        assert _db
        with _db.session() as conn:
            total = _db.count_alerts(conn, level=level, symbol=symbol)
            rows = _db.get_recent_alerts(
                conn, limit=limit, offset=offset, level=level, symbol=symbol
            )
        return {"items": [row_to_alert(r) for r in rows], "total": total}

    @app.get("/api/positions/open")
    async def open_positions():
        assert _db
        with _db.session() as conn:
            rows = _db.get_open_positions(conn, run_id="live")
            positions = [dict(r) for r in rows]
            symbols = sorted({p["symbol"] for p in positions})
            fallbacks = {p["symbol"]: float(p["entry_price"]) for p in positions}
            mark_prices = resolve_mark_prices(conn, symbols, _rest, fallbacks)
            fee_rate = spot_fee_rate(_config)
            for p in positions:
                price = mark_prices.get(p["symbol"], float(p["entry_price"]))
                value = float(p["quantity"]) * price
                entry = float(p["entry_cost_usdt"])
                pnl_usdt, pnl_pct = unrealized_pnl(entry, float(p["quantity"]), price, fee_rate)
                p["mark_price"] = price
                p["value_usdt"] = round(value, 2)
                p["pnl_usdt"] = round(pnl_usdt, 2)
                p["pnl_pct"] = round(pnl_pct, 2)
        return positions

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
    async def close_all_positions():
        assert _db and _rest
        try:
            return close_all_positions_manual(_db, _rest, _monitor_ref)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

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

    @app.get("/api/trades")
    async def list_trades(
        symbol: str | None = None,
        limit: int = Query(10, le=100),
        offset: int = Query(0, ge=0),
    ):
        assert _db
        with _db.session() as conn:
            total = _db.count_trades(conn, symbol=symbol)
            rows = _db.get_trades(conn, symbol=symbol, limit=limit, offset=offset)
        return {"items": [row_to_trade(r) for r in rows], "total": total}

    @app.get("/api/reports/dates")
    async def report_dates(
        limit: int = Query(30, le=100),
        offset: int = Query(0, ge=0),
    ):
        assert _db
        return fetch_report_dates(_db, limit=limit, offset=offset)

    @app.get("/api/reports/daily")
    async def daily_report(
        date: str | None = Query(None),
        limit: int = Query(10, le=100),
        offset: int = Query(0, ge=0),
    ):
        assert _db
        report_date = date or shanghai_today()
        return fetch_daily_report(_db, report_date, limit=limit, offset=offset)

    @app.get("/api/strategy/docs")
    async def strategy_docs():
        aggressive = bool(_monitor_ref and getattr(_monitor_ref, "aggressive", False))
        return build_strategy_docs(_config, aggressive=aggressive)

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
    async def balance_curve(limit: int = Query(500, le=2000)):
        assert _db
        initial = float(
            _config.get("trading", {}).get("paper", {}).get("initial_balance_usdt", 100_000)
        )
        with _db.session() as conn:
            rows = build_balance_curve(
                conn, rest=_rest, run_id="live", limit=limit, initial_balance=initial, config=_config
            )
        return rows

    @app.get("/api/market/hot")
    async def hot_market(limit: int = Query(30, le=100)):
        assert _db
        with _db.session() as conn:
            rows = _db.get_market_snapshots(conn, limit=limit)
        return [dict(r) for r in rows]

    @app.get("/api/market/quotes")
    async def market_quotes(
        market: str = Query("spot"),
        order_by: str = Query("change_5m_pct"),
        order_dir: str = Query("desc"),
        tab: str = Query("all"),
        limit: int | None = Query(None, ge=1, le=200),
        offset: int = Query(0, ge=0),
        q: str = Query(""),
    ):
        assert _db
        if limit is not None:
            return fetch_market_quotes_paged(
                _db,
                market=market,
                tab=tab,
                order_by=order_by,
                order_dir=order_dir,
                limit=limit,
                offset=offset,
                search=q,
            )
        return fetch_market_quotes_all(_db, market=market, order_by=order_by)

    @app.get("/api/chart/{symbol}")
    async def chart_analysis(
        symbol: str,
        interval: str = "5m",
        market: str = "spot",
        limit: int = Query(200, le=500),
    ):
        assert _db and _rest
        sym = symbol.upper()
        cache_key = (sym, interval, market, limit)
        cached = get_chart_payload(cache_key)
        if cached is not None:
            return cached

        meta = get_symbol_meta(sym)
        if meta is not None:
            alerts = meta["alerts"]
            trades = meta["trades"]
        else:
            with _db.session() as conn:
                alert_rows = _db.get_recent_alerts(conn, symbol=sym, limit=30)
                alerts = [dict(r) for r in alert_rows]
                trade_rows = _db.get_trades(conn, symbol=sym, limit=50)
                trades = [dict(r) for r in trade_rows]
            set_symbol_meta(sym, {"alerts": alerts, "trades": trades})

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
        set_chart_payload(cache_key, payload)
        return payload

    @app.get("/api/klines/{symbol}")
    async def klines_proxy(
        symbol: str,
        interval: str = "5m",
        market: str = "spot",
        limit: int = Query(200, le=1000),
    ):
        assert _rest
        from core.klines_cache import get_cached_klines

        raw = get_cached_klines(_rest, symbol.upper(), interval, market=market, limit=limit)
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

    @app.get("/api/symbols/{symbol}")
    async def symbol_detail(symbol: str):
        assert _db
        sym = symbol.upper()
        with _db.session() as conn:
            alerts = _db.get_recent_alerts(conn, symbol=sym, limit=20)
            trades = _db.get_trades(conn, symbol=sym, limit=20)
            snap = conn.execute(
                "SELECT * FROM market_snapshots WHERE symbol=? LIMIT 1", (sym,)
            ).fetchone()
        return {
            "symbol": sym,
            "snapshot": dict(snap) if snap else None,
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
