"""直接从币安（Demo/实盘）读取可用余额 — 供独立 api 进程使用。

Dashboard 的 api 容器是 read-only、没有 monitor_ref，不能走
monitor.exchange_wallets()；若不在这里拉交易所余额，现货现金会一直
停在本地 account_snapshots 的种子值（例如 5000），即使已经真实下单。
"""

from __future__ import annotations

import logging
from typing import Any

from trading.binance_signed import (
    BinanceSignedClient,
    demo_futures_base_url,
    demo_spot_base_url,
    resolve_demo_credentials,
)
from trading.mode_util import is_binance_demo, trading_mode

logger = logging.getLogger(__name__)


def _spot_client(config: dict[str, Any]) -> BinanceSignedClient:
    import os

    mode = trading_mode(config)
    delay = float(config.get("binance", {}).get("request_delay", 0.05))
    if mode == "live":
        key = os.environ.get("BINANCE_API_KEY", "").strip()
        secret = os.environ.get("BINANCE_API_SECRET", "").strip()
        base = str(config.get("binance", {}).get("spot_base_url") or "https://api.binance.com")
    else:
        key, secret = resolve_demo_credentials()
        base = demo_spot_base_url()
    if base.rstrip("/").endswith("/api"):
        base = base.rstrip("/")[: -len("/api")]
    return BinanceSignedClient(
        api_key=key, api_secret=secret, base_url=base.rstrip("/"), request_delay=delay
    )


def _futures_client(config: dict[str, Any]) -> BinanceSignedClient:
    import os

    mode = trading_mode(config)
    delay = float(config.get("binance", {}).get("request_delay", 0.05))
    if mode == "live":
        key = os.environ.get("BINANCE_API_KEY", "").strip()
        secret = os.environ.get("BINANCE_API_SECRET", "").strip()
        base = str(
            config.get("binance", {}).get("futures_base_url") or "https://fapi.binance.com"
        )
    else:
        key, secret = resolve_demo_credentials()
        base = demo_futures_base_url()
    return BinanceSignedClient(
        api_key=key, api_secret=secret, base_url=base.rstrip("/"), request_delay=delay
    )


def fetch_spot_account(config: dict[str, Any]) -> dict[str, Any] | None:
    """返回现货账户原始 payload（含 balances）；失败返回 None。"""
    client = None
    try:
        client = _spot_client(config)
        data = client.request("GET", "/api/v3/account", signed=True)
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("Direct spot account fetch failed: %s", exc)
        return None
    finally:
        if client is not None:
            client.close()


# 按 1:1 计入权益的美元稳定币（Demo 初始金常见 USDT+USDC；OKX/Bitget 常见 USD）
# 这些资产不应进入「开仓/持仓」列表，只作为现金展示。
USD_STABLE_ASSETS = frozenset(
    {
        "USDT",
        "USDC",
        "USD",
        "FDUSD",
        "TUSD",
        "BUSD",
        "USDP",
        "DAI",
        "USD1",
        "USDE",
        "USDD",
    }
)


def fetch_spot_free_usdt(config: dict[str, Any]) -> float | None:
    data = fetch_spot_account(config)
    if data is None:
        return None
    for bal in data.get("balances", []):
        if bal.get("asset") == "USDT":
            return float(bal.get("free") or 0)
    return 0.0


def fetch_spot_asset_balances(
    config: dict[str, Any],
    *,
    include_usdt: bool = False,
) -> list[dict[str, float | str]] | None:
    """现货非零资产列表：[{asset, free, locked, total}, ...]。"""
    data = fetch_spot_account(config)
    if data is None:
        return None
    out: list[dict[str, float | str]] = []
    for bal in data.get("balances", []) or []:
        asset = str(bal.get("asset") or "").upper()
        if not asset:
            continue
        if not include_usdt and asset == "USDT":
            continue
        free = float(bal.get("free") or 0)
        locked = float(bal.get("locked") or 0)
        total = free + locked
        if total <= 0:
            continue
        out.append({"asset": asset, "free": free, "locked": locked, "total": total})
    return out


def fetch_spot_equity_breakdown(
    config: dict[str, Any],
    *,
    rest: Any | None = None,
) -> dict[str, Any] | None:
    """现货总权益拆解（USDT 计价）。

    - 美元稳定币（含 USDC）按 1:1
    - 其它币尽量用 REST 现价；无价则跳过该币（不计入）
    """
    assets = fetch_spot_asset_balances(config, include_usdt=True)
    if assets is None:
        return None

    usdt = 0.0
    stables_ex_usdt = 0.0
    alts_value = 0.0
    by_asset: dict[str, float] = {}
    need_marks: list[str] = []
    alt_qty: dict[str, float] = {}

    for row in assets:
        asset = str(row.get("asset") or "").upper()
        qty = float(row.get("total") or 0)
        if not asset or qty <= 0:
            continue
        if asset in USD_STABLE_ASSETS:
            by_asset[asset] = round(qty, 8)
            if asset == "USDT":
                usdt += qty
            else:
                stables_ex_usdt += qty
            continue
        symbol = f"{asset}USDT"
        alt_qty[symbol] = qty
        need_marks.append(symbol)

    marks: dict[str, float] = {}
    if need_marks and rest is not None:
        try:
            if hasattr(rest, "get_spot_prices"):
                marks = rest.get_spot_prices(sorted(set(need_marks))) or {}
            else:
                for sym in sorted(set(need_marks)):
                    try:
                        marks[sym] = float(rest.get_spot_price(sym))
                    except Exception:
                        continue
        except Exception as exc:
            logger.warning("Spot equity mark fetch failed: %s", exc)

    for sym, qty in alt_qty.items():
        px = float(marks.get(sym) or 0)
        if px <= 0:
            continue
        val = qty * px
        alts_value += val
        by_asset[sym[:-4] if sym.endswith("USDT") else sym] = round(val, 8)

    total = usdt + stables_ex_usdt + alts_value
    return {
        "total": round(total, 2),
        "usdt": round(usdt, 2),
        "stables_ex_usdt": round(stables_ex_usdt, 2),
        "alts": round(alts_value, 2),
        "by_asset": by_asset,
    }


def fetch_exchange_total_equity(
    config: dict[str, Any] | None,
    *,
    rest: Any | None = None,
) -> dict[str, Any] | None:
    """现货全权益（含 USDC 等）+ 合约权益。"""
    cfg = config or {}
    if not (is_binance_demo(cfg) or trading_mode(cfg) == "live"):
        return None
    spot = fetch_spot_equity_breakdown(cfg, rest=rest)
    fut = fetch_futures_account_equity(cfg)
    if spot is None and fut is None:
        return None
    spot_total = float((spot or {}).get("total") or 0)
    fut_total = float(fut or 0)
    return {
        "equity": round(spot_total + fut_total, 2),
        "spot": round(spot_total, 2),
        "spot_usdt": float((spot or {}).get("usdt") or 0),
        "spot_stables_ex_usdt": float((spot or {}).get("stables_ex_usdt") or 0),
        "spot_alts": float((spot or {}).get("alts") or 0),
        "usdt_m": round(fut_total, 2),
        "includes_stables": True,
        "version": 2,
    }


def fetch_futures_available_usdt(config: dict[str, Any]) -> float | None:
    client = None
    try:
        client = _futures_client(config)
        data = client.request("GET", "/fapi/v2/balance", signed=True)
        for row in data if isinstance(data, list) else []:
            if row.get("asset") == "USDT":
                return float(row.get("availableBalance") or row.get("balance") or 0)
        return 0.0
    except Exception as exc:
        logger.warning("Direct futures USDT balance fetch failed: %s", exc)
        return None
    finally:
        if client is not None:
            client.close()


def fetch_exchange_wallets(config: dict[str, Any] | None) -> dict[str, float] | None:
    """binance_demo / live 下返回 {spot, usdt_m}；其它模式或失败返回 None。"""
    cfg = config or {}
    if not (is_binance_demo(cfg) or trading_mode(cfg) == "live"):
        return None
    spot = fetch_spot_free_usdt(cfg)
    fut = fetch_futures_available_usdt(cfg)
    if spot is None and fut is None:
        return None
    return {
        "spot": round(float(spot or 0.0), 2),
        "usdt_m": round(float(fut or 0.0), 2),
    }


def fetch_futures_position_risk(config: dict[str, Any]) -> list[dict[str, Any]] | None:
    """USDT-M 持仓（positionAmt != 0）。失败返回 None。"""
    client = None
    try:
        client = _futures_client(config)
        data = client.request("GET", "/fapi/v2/positionRisk", signed=True)
        rows = data if isinstance(data, list) else []
        out: list[dict[str, Any]] = []
        for row in rows:
            amt = float(row.get("positionAmt") or 0)
            if abs(amt) <= 0:
                continue
            out.append(dict(row))
        return out
    except Exception as exc:
        logger.warning("Direct futures positionRisk fetch failed: %s", exc)
        return None
    finally:
        if client is not None:
            client.close()


def fetch_futures_account_equity(config: dict[str, Any]) -> float | None:
    client = None
    try:
        client = _futures_client(config)
        data = client.request("GET", "/fapi/v2/account", signed=True)
        if not isinstance(data, dict):
            return None
        # totalMarginBalance ≈ 钱包 + 未实现；优先用它做合约权益
        for key in ("totalMarginBalance", "totalWalletBalance"):
            if data.get(key) is not None:
                return float(data.get(key) or 0)
        return 0.0
    except Exception as exc:
        logger.warning("Direct futures account equity fetch failed: %s", exc)
        return None
    finally:
        if client is not None:
            client.close()
