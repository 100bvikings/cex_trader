"""卖出检测。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from core.models import AlertLevel, Candle, Market, PumpMetrics, ScoreBreakdown
from core.pump_detector import compute_pump_metrics
from core.scoring.engine import ScoringEngine


@dataclass
class SellSignal:
    symbol: str
    market: Market
    alert_type: str
    level: AlertLevel
    score: ScoreBreakdown
    price: float
    reason: str
    signal_time: datetime
    hard_rule: bool = False


class SellDetector:
    def __init__(
        self,
        config: dict[str, Any],
        scoring: ScoringEngine,
        *,
        aggressive: bool = False,
    ) -> None:
        self.aggressive = aggressive
        ag = config.get("aggressive_mode", {})
        base_risk = config.get("scoring", {}).get("sell_risk", {})
        if aggressive and ag.get("enabled") and ag.get("sell_risk"):
            self.risk = {**base_risk, **ag["sell_risk"]}
        else:
            self.risk = base_risk
        self.scoring = scoring
        self.pump_cfg = config.get("pump", {})

    def check(
        self,
        symbol: str,
        candles: list[Candle],
        position: dict[str, Any],
        signal_time: datetime,
        interval_minutes: int = 5,
    ) -> SellSignal | None:
        entry_price = float(position["entry_price"])
        entry_cost = float(position["entry_cost_usdt"])
        peak_price = float(position["peak_price"])
        quantity = float(position["quantity"])
        entry_time = datetime.fromisoformat(position["entry_time"])

        price = candles[-1].close
        pnl_pct = (price - entry_price) / entry_price * 100

        # 更新峰值
        if price > peak_price:
            peak_price = price

        hard = self.risk.get("hard_rules_override", True)
        tp = self.risk.get("take_profit_pct")
        sl = self.risk.get("stop_loss_pct", 8)
        trail = self.risk.get("trailing_stop_pct", 12)
        max_hold = self.risk.get("max_hold_hours", 48)
        min_trail_profit = self.risk.get("min_trail_profit_pct", 0)
        disable_soft = self.risk.get("disable_soft_sell", False)

        if hard:
            if tp is not None and tp < 9000 and pnl_pct >= tp:
                return self._make_hard(symbol, price, signal_time, "SELL_TAKE_PROFIT", pnl_pct, entry_price)
            if pnl_pct <= -sl:
                return self._make_hard(symbol, price, signal_time, "SELL_STOP_LOSS", pnl_pct, entry_price)
            if peak_price > 0 and pnl_pct >= min_trail_profit:
                dd = (peak_price - price) / peak_price * 100
                if dd >= trail and pnl_pct > 0:
                    return self._make_hard(
                        symbol, price, signal_time, "SELL_TRAILING_STOP", pnl_pct, entry_price, extra=f"峰值${peak_price:.6g}"
                    )
            if signal_time - entry_time >= timedelta(hours=max_hold):
                return self._make_hard(symbol, price, signal_time, "SELL_TIME_STOP", pnl_pct, entry_price)

        if disable_soft:
            return None

        metrics = compute_pump_metrics(candles, Market.SPOT, self.pump_cfg, interval_minutes)
        score = self.scoring.score_sell(candles, metrics, Market.SPOT)
        score.details["kline_interval"] = f"{interval_minutes}m"
        level_str = self.scoring.sell_level_from_score(score)
        if level_str == "C":
            return None

        return SellSignal(
            symbol=symbol,
            market=Market.SPOT,
            alert_type="SELL_SOFT",
            level=AlertLevel(level_str),
            score=score,
            price=price,
            reason=f"卖出评分达标 ({interval_minutes}m K)",
            signal_time=signal_time,
            hard_rule=False,
        )

    def _make_hard(
        self,
        symbol: str,
        price: float,
        signal_time: datetime,
        alert_type: str,
        pnl_pct: float,
        entry_price: float,
        extra: str = "",
    ) -> SellSignal:
        reason = f"{alert_type} 盈亏{pnl_pct:+.1f}% 买入价${entry_price:.6g}"
        if extra:
            reason += f" {extra}"
        return SellSignal(
            symbol=symbol,
            market=Market.SPOT,
            alert_type=alert_type,
            level=AlertLevel.A,
            score=ScoreBreakdown(
                total=100.0,
                details={
                    "hard_rule": True,
                    "sell_rule": alert_type,
                    "pnl_pct": round(pnl_pct, 2),
                    "entry_price": entry_price,
                },
            ),
            price=price,
            reason=reason,
            signal_time=signal_time,
            hard_rule=True,
        )

    def updated_peak(self, position: dict[str, Any], price: float) -> float:
        return max(float(position["peak_price"]), price)
