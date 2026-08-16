"""实盘执行器 — 预留。"""

from __future__ import annotations

import os
from typing import Any

from trading.models import TradeRecord, TradeSignal


class LiveTradingExecutor:
    mode = "live"

    def __init__(self, config: dict[str, Any]) -> None:
        live = config.get("trading", {}).get("live", {})
        if live.get("enabled"):
            confirm = live.get("require_env_confirm", "")
            if confirm and os.environ.get(confirm.split("=")[0]) != confirm.split("=")[1]:
                raise RuntimeError("Live trading requires environment confirmation")
        self.enabled = live.get("enabled", False)

    def on_buy_signal(self, signal: TradeSignal) -> TradeRecord | None:
        raise NotImplementedError("Live trading not implemented yet")

    def on_sell_signal(self, signal: TradeSignal, position_id: int) -> TradeRecord | None:
        raise NotImplementedError("Live trading not implemented yet")

    def get_balance(self) -> float:
        return 0.0

    def get_open_positions(self) -> list[dict]:
        return []
