"""Telegram 通知。"""

from __future__ import annotations

from typing import Any

import httpx

from core.alert_direction import direction_label_zh, infer_alert_direction
from core.models import AlertSignal


def get_telegram_config(config: dict[str, Any]) -> dict[str, Any]:
    tg = config.get("telegram", {}) or {}
    return {
        "enabled": bool(tg.get("enabled")),
        "bot_token": str(tg.get("bot_token", "")).strip(),
        "chat_id": str(tg.get("chat_id", "")).strip(),
        "notify_levels": tg.get("notify_levels", ["S", "A", "B"]),
        # 默认只推开仓/平仓，避免评分告警刷屏
        "notify_alerts": bool(tg.get("notify_alerts", False)),
        "notify_trades": bool(tg.get("notify_trades", True)),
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
    direction = infer_alert_direction(
        signal.alert_type,
        score_breakdown=signal.score.to_dict() if signal.score else None,
    )
    label = direction_label_zh(direction)
    if direction == "LONG":
        emoji = "🚀"
    elif direction == "SHORT":
        emoji = "🔻"
    elif direction in ("EXIT_LONG", "EXIT_SHORT"):
        emoji = "📉"
    else:
        emoji = "ℹ️"
    lines = [
        f"{emoji} [{signal.level.value}][{label}][{signal.alert_type}]"
        f"[{signal.market.value.upper()}] {signal.symbol}",
        f"方向 {label}",
        f"总分 {sb.total:.0f} | 动{sb.momentum:.0f} 量{sb.volume_price:.0f} "
        f"技{sb.technical:.0f} 筹{sb.chip_leverage:.0f} 催{sb.catalyst:.0f} 资{sb.flow:.0f}",
        f"价格 ${signal.price:.6g}",
    ]
    if balance is not None:
        lines.append(f"💰 余额: {balance:,.2f} USDT")
    return "\n".join(lines)


def notify_signal(signal: AlertSignal, config: dict[str, Any], balance: float | None = None) -> None:
    """评分/信号告警推送（默认关闭，由 telegram.notify_alerts 控制）。"""
    tg = get_telegram_config(config)
    if not tg["notify_alerts"]:
        return
    if signal.level.value not in tg["notify_levels"]:
        return
    send_telegram(format_alert_message(signal, balance), config)


def format_trade_message(
    *,
    action: str,
    symbol: str,
    market: str,
    side: str,
    price: float,
    cost_usdt: float | None = None,
    pnl_pct: float | None = None,
    pnl_usdt: float | None = None,
    balance: float | None = None,
    alert_type: str = "",
    reason: str = "",
    order_no: str | None = None,
) -> str:
    """开仓/平仓文案。action: open | close"""
    mkt = (market or "spot").upper()
    act = (action or "open").lower()
    side_u = (side or "").upper()
    if act == "close":
        title = f"📉 [平仓][{mkt}] {symbol}"
    else:
        title = f"🚀 [开仓][{mkt}] {symbol}"
    lines = [title]
    if side_u:
        lines.append(f"方向 {side_u}")
    if alert_type:
        lines.append(f"类型 {alert_type}")
    lines.append(f"价格 ${price:.6g}")
    if cost_usdt is not None:
        lines.append(f"名义/保证金 {cost_usdt:,.2f} USDT")
    if pnl_pct is not None:
        extra = f" ({pnl_usdt:+.2f} USDT)" if pnl_usdt is not None else ""
        lines.append(f"盈亏 {pnl_pct:+.1f}%{extra}")
    if reason:
        lines.append(f"原因 {reason}")
    if order_no:
        lines.append(f"单号 {order_no}")
    if balance is not None:
        lines.append(f"💰 余额: {balance:,.2f} USDT")
    return "\n".join(lines)


def notify_trade(
    config: dict[str, Any],
    *,
    action: str,
    symbol: str,
    market: str,
    side: str,
    price: float,
    cost_usdt: float | None = None,
    pnl_pct: float | None = None,
    pnl_usdt: float | None = None,
    balance: float | None = None,
    alert_type: str = "",
    reason: str = "",
    order_no: str | None = None,
) -> None:
    """仅在实际开仓/平仓成功时推送。"""
    tg = get_telegram_config(config)
    if not tg["notify_trades"]:
        return
    send_telegram(
        format_trade_message(
            action=action,
            symbol=symbol,
            market=market,
            side=side,
            price=price,
            cost_usdt=cost_usdt,
            pnl_pct=pnl_pct,
            pnl_usdt=pnl_usdt,
            balance=balance,
            alert_type=alert_type,
            reason=reason,
            order_no=order_no,
        ),
        config,
    )
