"""交易所注册表 — 新增交易所时在此登记元数据，再补 factory/adapter。

前端 / API 只消费本模块输出的统一结构，避免页面硬编码 OKX/Bitget。
"""

from __future__ import annotations

import os
from typing import Any

from exchanges.account import (
    VenueAccountSummary,
    fetch_binance_account,
    fetch_bitget_account,
    fetch_okx_account,
)
from exchanges.factory import build_market_clients, build_trading_clients
from exchanges.types import ExchangeId

# 显示名 / 能力声明。新所：加一条 + Enum + factory 分支即可。
VENUE_META: dict[ExchangeId, dict[str, Any]] = {
    ExchangeId.BINANCE: {
        "name": "Binance",
        "name_zh": "币安",
        "supports_spot": True,
        "supports_futures": True,
        "primary": True,
    },
    ExchangeId.OKX: {
        "name": "OKX",
        "name_zh": "欧易",
        "supports_spot": True,
        "supports_futures": True,
        "primary": False,
    },
    ExchangeId.BITGET: {
        "name": "Bitget",
        "name_zh": "Bitget",
        "supports_spot": True,
        "supports_futures": True,
        "primary": False,
    },
}


def _binance_creds_configured(config: dict[str, Any]) -> bool:
    from trading.mode_util import is_binance_demo, trading_mode

    if is_binance_demo(config) or trading_mode(config) != "live":
        key = os.environ.get("BINANCE_DEMO_API_KEY", "").strip()
        secret = os.environ.get("BINANCE_DEMO_API_SECRET", "").strip()
    else:
        key = os.environ.get("BINANCE_API_KEY", "").strip()
        secret = os.environ.get("BINANCE_API_SECRET", "").strip()
    return bool(key and secret)


def _venue_enabled(config: dict[str, Any], exchange: ExchangeId) -> bool:
    ex_cfg = (config.get("exchanges") or {}) if config else {}
    if exchange == ExchangeId.BINANCE:
        return bool((ex_cfg.get("binance") or {}).get("enabled", True))
    if exchange == ExchangeId.OKX:
        return bool((ex_cfg.get("okx") or {}).get("enabled", False))
    if exchange == ExchangeId.BITGET:
        return bool((ex_cfg.get("bitget") or {}).get("enabled", False))
    return False


def _venue_demo(config: dict[str, Any], exchange: ExchangeId) -> bool:
    ex_cfg = (config.get("exchanges") or {}) if config else {}
    if exchange == ExchangeId.BINANCE:
        from trading.mode_util import is_binance_demo, trading_mode

        return is_binance_demo(config) or trading_mode(config) != "live"
    if exchange == ExchangeId.OKX:
        return bool((ex_cfg.get("okx") or {}).get("demo", True))
    if exchange == ExchangeId.BITGET:
        return bool((ex_cfg.get("bitget") or {}).get("demo", True))
    return True


def list_venue_descriptors(config: dict[str, Any]) -> list[dict[str, Any]]:
    """启用中的交易所描述（不含余额，轻量）。"""
    markets = build_market_clients(config)
    traders = build_trading_clients(config)
    preference = list((config.get("exchanges") or {}).get("preference") or [])
    order = [ExchangeId(x) for x in preference if x in ExchangeId._value2member_map_]
    for eid in ExchangeId:
        if eid not in order:
            order.append(eid)

    out: list[dict[str, Any]] = []
    for eid in order:
        if not _venue_enabled(config, eid):
            continue
        meta = VENUE_META.get(eid) or {"name": eid.value, "name_zh": eid.value}
        has_market = eid in markets
        if eid == ExchangeId.BINANCE:
            has_trading = _binance_creds_configured(config)
        else:
            has_trading = eid in traders
        out.append(
            {
                "id": eid.value,
                "name": meta.get("name", eid.value),
                "name_zh": meta.get("name_zh", eid.value),
                "enabled": True,
                "demo": _venue_demo(config, eid),
                "primary": bool(meta.get("primary")),
                "supports_spot": bool(meta.get("supports_spot", True)),
                "supports_futures": bool(meta.get("supports_futures", False)),
                "market_ready": has_market,
                "trading_ready": has_trading,
            }
        )
    return out


def fetch_venue_accounts(
    config: dict[str, Any],
    *,
    venue: str | None = None,
) -> list[dict[str, Any]]:
    """拉取各所账户摘要；venue=某 id 时只拉一个。"""
    traders = build_trading_clients(config)
    descriptors = list_venue_descriptors(config)
    want = (venue or "").strip().lower()
    results: list[dict[str, Any]] = []

    for desc in descriptors:
        eid = ExchangeId(desc["id"])
        if want and want not in ("all", "") and want != eid.value:
            continue

        summary: VenueAccountSummary
        if eid == ExchangeId.BINANCE:
            if not desc.get("trading_ready"):
                summary = VenueAccountSummary(
                    exchange=eid,
                    demo=desc["demo"],
                    connected=False,
                    error="credentials missing",
                )
            else:
                summary = fetch_binance_account(config)
        elif eid == ExchangeId.OKX:
            client = traders.get(ExchangeId.OKX)
            if not client:
                summary = VenueAccountSummary(
                    exchange=eid,
                    demo=desc["demo"],
                    connected=False,
                    error="credentials missing",
                )
            else:
                summary = fetch_okx_account(client)
        elif eid == ExchangeId.BITGET:
            client = traders.get(ExchangeId.BITGET)
            if not client:
                summary = VenueAccountSummary(
                    exchange=eid,
                    demo=desc["demo"],
                    connected=False,
                    error="credentials missing",
                )
            else:
                summary = fetch_bitget_account(client)
        else:
            summary = VenueAccountSummary(
                exchange=eid,
                demo=desc["demo"],
                connected=False,
                error="unsupported",
            )

        payload = {**desc, **summary.to_dict()}
        # to_dict 已含 exchange；与 id 对齐
        payload["id"] = eid.value
        results.append(payload)

    return results


def venues_aggregate(accounts: list[dict[str, Any]]) -> dict[str, Any]:
    """全部交易所合计（用于总览）。"""
    equity = 0.0
    spot = 0.0
    futures = 0.0
    connected_n = 0
    for a in accounts:
        if a.get("connected"):
            connected_n += 1
            if a.get("equity_usdt") is not None:
                equity += float(a["equity_usdt"])
            if a.get("spot_usdt") is not None:
                spot += float(a["spot_usdt"])
            if a.get("futures_usdt") is not None:
                futures += float(a["futures_usdt"])
    return {
        "venues": len(accounts),
        "connected": connected_n,
        "equity_usdt": round(equity, 2),
        "spot_usdt": round(spot, 2),
        "futures_usdt": round(futures, 2),
    }
