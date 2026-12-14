from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from notifier.telegram import notify_trade, send_telegram
from runtime.event_bus import bus
from runtime.event_forwarder import forward_event

if TYPE_CHECKING:
    from live.ports import MonitorHost

logger = logging.getLogger("monitor.notify")


class NotifyService:
    """Telegram + dashboard EventBus 推送（开/平仓副作用出口）。"""

    def __init__(self, host: "MonitorHost") -> None:
        self._h = host

    def push_dashboard_event(self, payload: dict) -> None:
        asyncio.create_task(bus.publish(payload))
        forward_event(self._h.config, payload)

    def notify_risk(self, message: str) -> None:
        """风控事件（如账户熔断）：TG 推送不受 notify_trades 开关影响。"""

        def _send() -> None:
            try:
                send_telegram(message, self._h.config)
            except Exception as exc:
                logger.warning("risk telegram failed: %s", exc)

        try:
            asyncio.get_running_loop().run_in_executor(None, _send)
        except RuntimeError:
            _send()
        self.push_dashboard_event({"type": "risk", "data": {"message": message}})

    def notify_trade(
        self,
        *,
        action: str,
        symbol: str,
        market: str,
        side: str,
        price: float,
        rec=None,
        alert_type: str = "",
        reason: str = "",
        balance: float | None = None,
        ) -> None:
        """TG：只在真实开/平仓成功时推送（评分告警默认不推）。"""
        bal = balance
        if bal is None and rec is not None:
            bal = getattr(rec, "balance_after", None)
        notify_trade(
            self._h.config,
            action=action,
            symbol=symbol,
            market=market,
            side=side,
            price=price,
            cost_usdt=getattr(rec, "cost_usdt", None) if rec is not None else None,
            pnl_pct=getattr(rec, "pnl_pct", None) if rec is not None else None,
            pnl_usdt=getattr(rec, "pnl_usdt", None) if rec is not None else None,
            balance=bal,
            alert_type=alert_type,
            reason=reason,
            order_no=getattr(rec, "order_no", None) if rec is not None else None,
        )
