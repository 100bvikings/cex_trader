"""历史 K 线加载。"""

from __future__ import annotations

from datetime import datetime, timezone

from binance.rest_client import BinanceRestClient
from core.models import Candle


def parse_interval_minutes(interval: str) -> int:
    if interval.endswith("m"):
        return int(interval[:-1])
    if interval.endswith("h"):
        return int(interval[:-1]) * 60
    if interval.endswith("d"):
        return int(interval[:-1]) * 24 * 60
    return 5


def load_candles(
    client: BinanceRestClient,
    symbol: str,
    interval: str,
    start: datetime,
    end: datetime,
    market: str = "spot",
) -> list[Candle]:
    raw = client.fetch_klines_range(symbol, interval, start, end, market=market)
    return [Candle.from_kline(k) for k in raw]


def ms_to_datetime(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
