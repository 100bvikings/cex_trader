"""交易模式辅助。"""

from __future__ import annotations

from typing import Any


def trading_mode(config: dict[str, Any] | None) -> str:
    mode = str((config or {}).get("trading", {}).get("mode") or "paper").strip().lower()
    if mode in ("demo", "binance-demo", "binance_demo_trading"):
        return "binance_demo"
    return mode


def is_binance_demo(config: dict[str, Any] | None) -> bool:
    return trading_mode(config) == "binance_demo"


def is_exchange_execution(config: dict[str, Any] | None) -> bool:
    """下单走交易所（Demo 或实盘），本地不模拟手续费/资金费。"""
    return trading_mode(config) in ("binance_demo", "live")
