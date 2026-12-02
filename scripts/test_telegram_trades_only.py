"""Telegram：默认仅开/平仓推送，评分告警关闭。"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

from core.models import AlertLevel, AlertSignal, Market, PumpMetrics, ScoreBreakdown
from notifier.telegram import (
    format_trade_message,
    get_telegram_config,
    notify_signal,
    notify_trade,
)


def _signal() -> AlertSignal:
    return AlertSignal(
        symbol="VANAUSDT",
        market=Market.SPOT,
        alert_type="PUMP_SPOT",
        level=AlertLevel.A,
        score=ScoreBreakdown(total=81, momentum=50),
        price=1.23,
        metrics=PumpMetrics(),
        signal_time=datetime.now(timezone.utc),
    )


def test_defaults_trades_only() -> None:
    tg = get_telegram_config({"telegram": {"enabled": True}})
    assert tg["notify_alerts"] is False
    assert tg["notify_trades"] is True


def test_notify_signal_skipped_by_default() -> None:
    cfg = {"telegram": {"enabled": True, "bot_token": "t", "chat_id": "1"}}
    with patch("notifier.telegram.send_telegram") as send:
        notify_signal(_signal(), cfg, balance=1000)
        send.assert_not_called()


def test_notify_signal_when_alerts_enabled() -> None:
    cfg = {
        "telegram": {
            "enabled": True,
            "bot_token": "t",
            "chat_id": "1",
            "notify_alerts": True,
            "notify_levels": ["A"],
        }
    }
    with patch("notifier.telegram.send_telegram") as send:
        notify_signal(_signal(), cfg, balance=1000)
        send.assert_called_once()
        assert "VANAUSDT" in send.call_args.args[0]


def test_notify_trade_sends() -> None:
    cfg = {"telegram": {"enabled": True, "bot_token": "t", "chat_id": "1"}}
    with patch("notifier.telegram.send_telegram") as send:
        notify_trade(
            cfg,
            action="open",
            symbol="VANAUSDT",
            market="spot",
            side="BUY",
            price=1.23,
            cost_usdt=200,
            balance=9800,
            alert_type="PUMP_SPOT",
            order_no="T1",
        )
        send.assert_called_once()
        text = send.call_args.args[0]
        assert "[开仓]" in text
        assert "VANAUSDT" in text
        assert "200.00" in text


def test_notify_trade_can_disable() -> None:
    cfg = {
        "telegram": {
            "enabled": True,
            "bot_token": "t",
            "chat_id": "1",
            "notify_trades": False,
        }
    }
    with patch("notifier.telegram.send_telegram") as send:
        notify_trade(
            cfg,
            action="close",
            symbol="VANAUSDT",
            market="spot",
            side="SELL",
            price=1.5,
            pnl_pct=10.0,
        )
        send.assert_not_called()


def test_format_close_message() -> None:
    text = format_trade_message(
        action="close",
        symbol="VANAUSDT",
        market="usdt_m",
        side="SHORT",
        price=2.0,
        pnl_pct=-3.5,
        pnl_usdt=-7.0,
        reason="stop_loss",
    )
    assert "[平仓]" in text
    assert "SHORT" in text
    assert "-3.5%" in text


if __name__ == "__main__":
    test_defaults_trades_only()
    test_notify_signal_skipped_by_default()
    test_notify_signal_when_alerts_enabled()
    test_notify_trade_sends()
    test_notify_trade_can_disable()
    test_format_close_message()
    print("ok")
