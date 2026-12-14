"""模拟盘流水单号。"""

from __future__ import annotations

from datetime import datetime

# 同一秒内多次开平仓（分批、替槽）不能撞 UNIQUE(exchange, order_no)
_ORDER_SEQ = 0


def make_order_no(side: str, symbol: str, signal_time: datetime) -> str:
    """格式：BUYBMTUSDT20260809T170703000001（side + 币种 + 流水时间 + 序列）"""
    global _ORDER_SEQ
    _ORDER_SEQ = (_ORDER_SEQ + 1) % 1_000_000
    ts = signal_time.strftime("%Y%m%dT%H%M%S")
    return f"{side.upper()}{symbol.upper()}{ts}{_ORDER_SEQ:06d}"


def make_alert_no(symbol: str, signal_time: datetime) -> str:
    """格式：ALERTEPICUSDT20260809T183719（ALERT + 币种 + 流水时间）"""
    ts = signal_time.strftime("%Y%m%dT%H%M%S")
    return f"ALERT{symbol.upper()}{ts}"
