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


def build_trading_clients(config: dict[str, Any]) -> dict[ExchangeId, ExchangeTradingClient]:
    """仅当配置了对应 API Key 时构建交易客户端（支持 demo）。"""
    ex_cfg = (config.get("exchanges") or {}) if config else {}
    out: dict[ExchangeId, ExchangeTradingClient] = {}

    ocfg = ex_cfg.get("okx") or {}
    if ocfg.get("enabled", False):
        key = str(ocfg.get("api_key") or os.environ.get("OKX_API_KEY") or "").strip()
        secret = str(ocfg.get("api_secret") or os.environ.get("OKX_API_SECRET") or "").strip()
        phrase = str(ocfg.get("passphrase") or os.environ.get("OKX_PASSPHRASE") or "").strip()
        if key and secret and phrase:
            out[ExchangeId.OKX] = OkxTradingClient(
                api_key=key,
                api_secret=secret,
                passphrase=phrase,
                demo=bool(ocfg.get("demo", True)),
                base_url=str(ocfg.get("base_url") or "https://www.okx.com"),
            )
            logger.info("OKX trading client ready (demo=%s)", ocfg.get("demo", True))

    gcfg = ex_cfg.get("bitget") or {}
    if gcfg.get("enabled", False):
        key = str(gcfg.get("api_key") or os.environ.get("BITGET_API_KEY") or "").strip()
        secret = str(gcfg.get("api_secret") or os.environ.get("BITGET_API_SECRET") or "").strip()
        phrase = str(gcfg.get("passphrase") or os.environ.get("BITGET_PASSPHRASE") or "").strip()
        if key and secret and phrase:
            out[ExchangeId.BITGET] = BitgetTradingClient(
                api_key=key,
                api_secret=secret,
                passphrase=phrase,
                demo=bool(gcfg.get("demo", True)),
                base_url=str(gcfg.get("base_url") or "https://api.bitget.com"),
            )
            logger.info("Bitget trading client ready (demo=%s)", gcfg.get("demo", True))

    return out
