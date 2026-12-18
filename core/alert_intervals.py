"""告警 K 线周期 — 买卖技术指标均在告警层计算。"""

from __future__ import annotations

from typing import Any

from core.pump_detector import interval_to_minutes


def buy_alert_kline_interval(config: dict[str, Any]) -> str:
    """买入告警发现周期；默认 15m，便于更早捕捉泵启动。"""
    return config.get("runtime", {}).get("buy_alert_kline_interval", "15m")


def buy_alert_confirm_interval(config: dict[str, Any]) -> str:
    """买入告警质量确认周期（HTF）；默认 4h。"""
    return config.get("runtime", {}).get("buy_alert_confirm_interval", "4h")


def sell_alert_kline_interval(config: dict[str, Any]) -> str:
    return config.get("runtime", {}).get("sell_alert_kline_interval", "1h")


def sell_patrol_kline_intervals(config: dict[str, Any]) -> list[str]:
    runtime = config.get("runtime", {})
    multi = runtime.get("position_patrol_kline_intervals")
    if multi:
        return list(multi)
    return [runtime.get("position_patrol_kline_interval", sell_alert_kline_interval(config))]


def interval_minutes_for(interval: str) -> int:
    return interval_to_minutes(interval)
