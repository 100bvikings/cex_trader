"""K 线形态插件接口。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from core.models import Candle


@dataclass
class PatternResult:
    pattern_id: str
    score: float
    direction: str


class PatternDetector(Protocol):
    pattern_id: str

    def detect(self, candles: list[Candle]) -> PatternResult | None: ...
