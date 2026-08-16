"""Telegram 通知。"""

from __future__ import annotations

from typing import Any

import httpx

from core.models import AlertSignal


def get_telegram_config(config: dict[str, Any]) -> dict[str, Any]:
    tg = config.get("telegram", {})
    return {
        "enabled": bool(tg.get("enabled")),
        "bot_token": str(tg.get("bot_token", "")).strip(),
        "chat_id": str(tg.get("chat_id", "")).strip(),
        "notify_levels": tg.get("notify_levels", ["S", "A", "B"]),
    }


def send_telegram(message: str, config: dict[str, Any]) -> None:
    tg = get_telegram_config(config)
    if not tg["enabled"]:
        return
    token, chat_id = tg["bot_token"], tg["chat_id"]
    if not token or not chat_id:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(
            url,
            json={"chat_id": chat_id, "text": message, "disable_web_page_preview": True},
        )
        resp.raise_for_status()


def send_test_message(config: dict[str, Any]) -> None:
    send_telegram(
        "✅ 币安妖币监控 — Telegram 配置成功\n"
        "Binance Pump Monitor is connected.",
        config,
    )


def format_alert_message(signal: AlertSignal, balance: float | None = None) -> str:
    sb = signal.score
    lines = [
        f"{'🚀' if 'SELL' not in signal.alert_type else '📉'} "
        f"[{signal.level.value}][{signal.alert_type}][{signal.market.value.upper()}] {signal.symbol}",
        f"总分 {sb.total:.0f} | 动{sb.momentum:.0f} 量{sb.volume_price:.0f} "
        f"技{sb.technical:.0f} 筹{sb.chip_leverage:.0f} 催{sb.catalyst:.0f} 资{sb.flow:.0f}",
        f"价格 ${signal.price:.6g}",
    ]
    if balance is not None:
        lines.append(f"💰 余额: {balance:,.2f} USDT")
    return "\n".join(lines)


def notify_signal(signal: AlertSignal, config: dict[str, Any], balance: float | None = None) -> None:
    tg = get_telegram_config(config)
    if signal.level.value not in tg["notify_levels"]:
        return
    send_telegram(format_alert_message(signal, balance), config)
