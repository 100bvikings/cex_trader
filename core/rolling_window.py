"""WS ticker 滚动窗口。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class TickPoint:
    ts: datetime
    price: float
    quote_volume: float


@dataclass
class RollingWindow:
    symbol: str
    max_seconds: int = 3600
    points: deque[TickPoint] = field(default_factory=deque)

    def update(self, price: float, quote_volume: float, ts: datetime | None = None) -> None:
        now = ts or datetime.now(timezone.utc)
        self.points.append(TickPoint(now, price, quote_volume))
        cutoff = now.timestamp() - self.max_seconds
        while self.points and self.points[0].ts.timestamp() < cutoff:
            self.points.popleft()

    def change_pct(self, seconds: int) -> float:
        if len(self.points) < 2:
            return 0.0
        now = self.points[-1]
        target_ts = now.ts.timestamp() - seconds
        baseline = self.points[0]
        for p in self.points:
            if p.ts.timestamp() >= target_ts:
                baseline = p
                break
        if baseline.price <= 0:
            return 0.0
        return (now.price - baseline.price) / baseline.price * 100

    def volume_delta(self, seconds: int) -> float:
        if len(self.points) < 2:
            return 0.0
        now = self.points[-1]
        target_ts = now.ts.timestamp() - seconds
        old_vol = self.points[0].quote_volume
        for p in self.points:
            if p.ts.timestamp() >= target_ts:
                old_vol = p.quote_volume
                break
        return max(0.0, now.quote_volume - old_vol)


class RollingWindowStore:
    def __init__(self) -> None:
        self._windows: dict[str, RollingWindow] = {}

    def get(self, symbol: str) -> RollingWindow:
        if symbol not in self._windows:
            self._windows[symbol] = RollingWindow(symbol)
        return self._windows[symbol]

    def try_get(self, symbol: str) -> RollingWindow | None:
        return self._windows.get(symbol)

    def items(self) -> list[tuple[str, RollingWindow]]:
        return list(self._windows.items())

    def update_from_ticker(self, ticker: dict[str, Any]) -> RollingWindow:
        sym = ticker.get("s", "")
        price = float(ticker.get("c", 0))
        qvol = float(ticker.get("q", 0))
        w = self.get(sym)
        w.update(price, qvol)
        return w
