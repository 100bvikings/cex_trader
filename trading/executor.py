"""交易执行器抽象。"""

from __future__ import annotations

from typing import Protocol

from trading.models import TradeRecord, TradeSignal


class TradingExecutor(Protocol):
    mode: str

    def on_buy_signal(self, signal: TradeSignal) -> TradeRecord | None: ...
    def on_sell_signal(self, signal: TradeSignal, position_id: int) -> TradeRecord | None: ...
    def get_balance(self) -> float: ...
    def get_open_positions(self) -> list[dict]: ...
