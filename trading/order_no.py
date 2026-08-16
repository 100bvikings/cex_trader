"""模拟盘流水单号。"""

from __future__ import annotations

from datetime import datetime


def make_order_no(side: str, symbol: str, signal_time: datetime) -> str:
    """格式：BUYBMTUSDT20260809T170703（side + 币种 + 流水时间）"""
    ts = signal_time.strftime("%Y%m%dT%H%M%S")
    return f"{side.upper()}{symbol.upper()}{ts}"


def make_alert_no(symbol: str, signal_time: datetime) -> str:
    """格式：ALERTEPICUSDT20260809T183719（ALERT + 币种 + 流水时间）"""
    ts = signal_time.strftime("%Y%m%dT%H%M%S")
    return f"ALERT{symbol.upper()}{ts}"
