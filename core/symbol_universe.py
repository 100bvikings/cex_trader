"""普通币安信号的交易宇宙。

``filters.usdt_m.include_symbols`` 非空时，普通告警、涨幅榜、技术开仓和告警跟单
只覆盖名单内合约。名单为空则不限制，兼容旧配置与合成数据测试。

股票永续属于另一套开仓策略，不受这份名单限制。Upbit 上币、币安上币事件和
Dashboard 手动开仓走单独路径，可以开名单外的合约。已有持仓的巡检与平仓也不看名单。
"""

from __future__ import annotations

from typing import Any

from core.tradfi_stocks import is_stock_perp

# 这些开仓不是普通币安信号，允许落在 include_symbols 之外。
ALLOWLIST_BYPASS_ALERTS = frozenset(
    {
        "UPBIT_LISTING",
        "LISTING_LIVE",
        "LISTING_ANNOUNCE",
        "MANUAL_OPEN",
    }
)


def include_symbols(config: dict[str, Any] | None) -> list[str]:
    raw = ((config or {}).get("filters") or {}).get("usdt_m", {}).get("include_symbols") or []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        sym = str(item or "").strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        out.append(sym)
    return out


def ordinary_signal_symbol_allowed(config: dict[str, Any] | None, symbol: str) -> bool:
    """普通信号是否允许扫描、告警或自动开仓。"""
    allow = include_symbols(config)
    if not allow:
        return True
    sym = str(symbol or "").strip().upper()
    if sym in allow:
        return True
    return is_stock_perp(sym)


def futures_open_allowed(
    config: dict[str, Any] | None,
    symbol: str,
    alert_type: str | None,
) -> bool:
    """合约开仓是否允许。上币强制开仓和手动开仓绕过普通信号名单。"""
    alert = str(alert_type or "").strip().upper()
    if alert in ALLOWLIST_BYPASS_ALERTS or alert.startswith("MANUAL"):
        return True
    return ordinary_signal_symbol_allowed(config, symbol)
