"""持仓巡检 — 独立于买入告警，定期评估是否应卖出。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from analysis.db import Database
from binance.rest_client import BinanceRestClient
from core.models import Candle
from core.pump_detector import interval_to_minutes
from core.sell_detector import SellDetector, SellSignal
from trading.paper import PaperTradingExecutor

logger = logging.getLogger(__name__)


@dataclass
class PatrolHit:
    sell: SellSignal
    position: dict[str, Any]
    candles: list[Candle]
    kline_interval: str = "5m"


def _pick_sell_hit(
    candidates: list[tuple[str, SellSignal, list[Candle]]],
) -> tuple[str, SellSignal, list[Candle]] | None:
    """优先 5m 硬规则，其次 5m 软卖，再次 15m 软/硬。"""
    hard = [c for c in candidates if c[1].hard_rule]
    if hard:
        hard.sort(key=lambda x: (0 if x[0] == "5m" else 1))
        return hard[0]
    soft = [c for c in candidates if not c[1].hard_rule]
    if not soft:
        return None
    soft.sort(key=lambda x: (0 if x[0] == "5m" else 1))
    return soft[0]


def evaluate_open_positions(
    *,
    positions: list[dict[str, Any]],
    rest: BinanceRestClient,
    sell_detector: SellDetector,
    paper: PaperTradingExecutor,
    db: Database,
    signal_time: datetime | None = None,
    patrol_kline_interval: str = "1h",
    patrol_kline_intervals: list[str] | None = None,
) -> list[PatrolHit]:
    """拉取持仓币种 K 线（支持 5m+15m 多周期），更新峰值并检测卖出信号。"""
    if not positions:
        return []

    intervals = patrol_kline_intervals or [patrol_kline_interval]
    now = signal_time or datetime.now(timezone.utc)
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for pos in positions:
        by_symbol.setdefault(pos["symbol"], []).append(pos)

    hits: list[PatrolHit] = []
    for symbol, sym_positions in by_symbol.items():
        try:
            mark = 0.0
            interval_candles: dict[str, list[Candle]] = {}
            for interval in intervals:
                raw = rest.get_klines(symbol, interval, market="spot", limit=72)
                candles = [Candle.from_kline(k) for k in raw]
                if candles:
                    interval_candles[interval] = candles
                    mark = max(mark, candles[-1].high, candles[-1].close)

            if not interval_candles:
                continue

            ema_cfg = sell_detector.risk.get("ema_death_cross", {})
            daily_candles: list[Candle] | None = None
            if ema_cfg.get("enabled"):
                ema_interval = str(ema_cfg.get("interval", "1d"))
                slow = int(ema_cfg.get("slow_period", 50))
                try:
                    raw_d = rest.get_klines(
                        symbol,
                        ema_interval,
                        market="spot",
                        limit=max(80, slow + 10),
                    )
                    daily_candles = [Candle.from_kline(k) for k in raw_d]
                except Exception as exc:
                    logger.warning("EMA patrol klines %s %s: %s", symbol, ema_interval, exc)

            for pos in sym_positions:
                with db.session() as conn:
                    paper.update_peak(pos["id"], mark, conn)
                    pos["peak_price"] = paper._positions[pos["id"]]["peak_price"]

                candidates: list[tuple[str, SellSignal, list[Candle]]] = []
                for interval, candles in interval_candles.items():
                    iv_min = interval_to_minutes(interval)
                    sell = sell_detector.check(
                        symbol,
                        candles,
                        pos,
                        now,
                        interval_minutes=iv_min,
                        daily_candles=daily_candles,
                    )
                    if sell:
                        candidates.append((interval, sell, candles))

                picked = _pick_sell_hit(candidates)
                if picked:
                    interval, sell, candles = picked
                    hits.append(
                        PatrolHit(
                            sell=sell,
                            position=pos,
                            candles=candles,
                            kline_interval=interval,
                        )
                    )
        except Exception as exc:
            logger.warning("Position patrol %s failed: %s", symbol, exc)
    return hits
