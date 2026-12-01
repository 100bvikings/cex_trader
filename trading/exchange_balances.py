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


def fetch_spot_free_usdt(config: dict[str, Any]) -> float | None:
    client = None
    try:
        client = _spot_client(config)
        data = client.request("GET", "/api/v3/account", signed=True)
        for bal in data.get("balances", []):
            if bal.get("asset") == "USDT":
                return float(bal.get("free") or 0)
        return 0.0
    except Exception as exc:
        logger.warning("Direct spot USDT balance fetch failed: %s", exc)
        return None
    finally:
        if client is not None:
            client.close()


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
