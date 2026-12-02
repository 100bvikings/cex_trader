"""从 config 构建多交易所行情客户端。"""

from __future__ import annotations

import logging
import os
from typing import Any

from exchanges.binance_adapter import BinanceMarketClient
from exchanges.bitget_adapter import BitgetMarketClient, BitgetTradingClient
from exchanges.okx_adapter import OkxMarketClient, OkxTradingClient
from exchanges.protocol import ExchangeMarketClient, ExchangeTradingClient
from exchanges.types import ExchangeId

logger = logging.getLogger(__name__)


def build_market_clients(config: dict[str, Any]) -> dict[ExchangeId, ExchangeMarketClient]:
    """按 exchanges.*.enabled 启用行情客户端；默认至少启用 binance。"""
    ex_cfg = (config.get("exchanges") or {}) if config else {}
    clients: dict[ExchangeId, ExchangeMarketClient] = {}

    bcfg = ex_cfg.get("binance") or {}
    if bcfg.get("enabled", True):
        binance = config.get("binance") or {}
        clients[ExchangeId.BINANCE] = BinanceMarketClient(
            spot_base_url=str(bcfg.get("spot_base_url") or binance.get("spot_base_url") or "https://api.binance.com"),
            futures_base_url=str(
                bcfg.get("futures_base_url") or binance.get("futures_base_url") or "https://fapi.binance.com"
            ),
        )

    ocfg = ex_cfg.get("okx") or {}
    if ocfg.get("enabled", False):
        clients[ExchangeId.OKX] = OkxMarketClient(
            base_url=str(ocfg.get("base_url") or "https://www.okx.com"),
        )

    gcfg = ex_cfg.get("bitget") or {}
    if gcfg.get("enabled", False):
        clients[ExchangeId.BITGET] = BitgetMarketClient(
            base_url=str(gcfg.get("base_url") or "https://api.bitget.com"),
        )

    if not clients:
        clients[ExchangeId.BINANCE] = BinanceMarketClient()
    return clients


def _creds_for_venue(
    venue_cfg: dict[str, Any],
    *,
    demo: bool,
    demo_env: tuple[str, str, str],
    live_env: tuple[str, str, str],
) -> tuple[str, str, str]:
    """模拟盘 / 实盘密钥分离（对齐币安 BINANCE_DEMO_* vs BINANCE_*）。"""
    if demo:
        key = str(
            venue_cfg.get("demo_api_key")
            or os.environ.get(demo_env[0])
            or ""
        ).strip()
        secret = str(
            venue_cfg.get("demo_api_secret")
            or os.environ.get(demo_env[1])
            or ""
        ).strip()
        phrase = str(
            venue_cfg.get("demo_passphrase")
            or os.environ.get(demo_env[2])
            or ""
        ).strip()
    else:
        key = str(
            venue_cfg.get("api_key") or os.environ.get(live_env[0]) or ""
        ).strip()
        secret = str(
            venue_cfg.get("api_secret") or os.environ.get(live_env[1]) or ""
        ).strip()
        phrase = str(
            venue_cfg.get("passphrase") or os.environ.get(live_env[2]) or ""
        ).strip()
    return key, secret, phrase


def build_trading_clients(config: dict[str, Any]) -> dict[ExchangeId, ExchangeTradingClient]:
    """仅当配置了对应 API Key 时构建交易客户端（Demo/Live 密钥分开）。"""
    ex_cfg = (config.get("exchanges") or {}) if config else {}
    out: dict[ExchangeId, ExchangeTradingClient] = {}

    ocfg = ex_cfg.get("okx") or {}
    if ocfg.get("enabled", False):
        demo = bool(ocfg.get("demo", True))
        key, secret, phrase = _creds_for_venue(
            ocfg,
            demo=demo,
            demo_env=("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE"),
            live_env=("OKX_API_KEY", "OKX_API_SECRET", "OKX_PASSPHRASE"),
        )
        if key and secret and phrase:
            out[ExchangeId.OKX] = OkxTradingClient(
                api_key=key,
                api_secret=secret,
                passphrase=phrase,
                demo=demo,
                base_url=str(ocfg.get("base_url") or "https://www.okx.com"),
            )
            logger.info("OKX trading client ready (demo=%s)", demo)

    gcfg = ex_cfg.get("bitget") or {}
    if gcfg.get("enabled", False):
        demo = bool(gcfg.get("demo", True))
        key, secret, phrase = _creds_for_venue(
            gcfg,
            demo=demo,
            demo_env=("BITGET_DEMO_API_KEY", "BITGET_DEMO_API_SECRET", "BITGET_DEMO_PASSPHRASE"),
            live_env=("BITGET_API_KEY", "BITGET_API_SECRET", "BITGET_PASSPHRASE"),
        )
        if key and secret and phrase:
            out[ExchangeId.BITGET] = BitgetTradingClient(
                api_key=key,
                api_secret=secret,
                passphrase=phrase,
                demo=demo,
                base_url=str(gcfg.get("base_url") or "https://api.bitget.com"),
            )
            logger.info("Bitget trading client ready (demo=%s)", demo)

    return out
