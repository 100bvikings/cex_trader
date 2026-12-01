"""卖出检测。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from core.indicators import detect_ema_death_cross
from core.models import AlertLevel, Candle, Market, PumpMetrics, ScoreBreakdown
from core.profit_management import effective_stop_loss_pct, evaluate_profit_actions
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
    close_pct: float = 100.0
    level_key: str | None = None


class SellDetector:
    def __init__(
        self,
        config: dict[str, Any],
        scoring: ScoringEngine,
        *,
        aggressive: bool = False,
    ) -> None:
        self.aggressive = aggressive
        self._full_config = config
        ag = config.get("aggressive_mode", {})
        base_risk = config.get("scoring", {}).get("sell_risk", {})
        if aggressive and ag.get("enabled") and ag.get("sell_risk"):
            self.risk = {**base_risk, **ag["sell_risk"]}
        else:
            self.risk = base_risk
        self.scoring = scoring
        self.pump_cfg = config.get("pump", {})
        self._ema_death = self.risk.get("ema_death_cross", {})

    def check(
        self,
        symbol: str,
        candles: list[Candle],
        position: dict[str, Any],
        signal_time: datetime,
        interval_minutes: int = 5,
        *,
        daily_candles: list[Candle] | None = None,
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
        sl = effective_stop_loss_pct(self._full_config, "spot", float(self.risk.get("stop_loss_pct", 8)))
        trail = float(self.risk.get("trailing_stop_pct", 12))
        max_hold = float(self.risk.get("max_hold_hours", 48))
        meta = position.get("_pos_meta")
        if isinstance(meta, dict) and meta.get("max_hold_hours") is not None:
            max_hold = float(meta["max_hold_hours"])
        disable_soft = self.risk.get("disable_soft_sell", False)
        taken = set(position.get("_partial_taken") or [])

        if hard:
            ema_sig = self._check_ema_death_cross(
                symbol, daily_candles, price, signal_time, pnl_pct, entry_price
            )
            if ema_sig:
                return ema_sig
            if pnl_pct <= -sl:
                return self._make_hard(symbol, price, signal_time, "SELL_STOP_LOSS", pnl_pct, entry_price)
            # 分批止盈 / 脉冲快盈 / 底仓趋势退出（优先于一次性全平止盈）
            for act in evaluate_profit_actions(
                candles,
                side="spot",
                pnl_pct=pnl_pct,
                config=self._full_config,
                taken=taken,
            ):
                return self._make_hard(
                    symbol,
                    price,
                    signal_time,
                    act.alert_type,
                    pnl_pct,
                    entry_price,
                    extra=act.reason,
                    close_pct=act.close_pct,
                    level_key=act.level_key,
                )
            if tp is not None and tp < 9000 and pnl_pct >= tp:
                return self._make_hard(symbol, price, signal_time, "SELL_TAKE_PROFIT", pnl_pct, entry_price)
            trail_sig = self._check_peak_trailing_stop(
                symbol, price, signal_time, pnl_pct, entry_price, peak_price, trail
            )
            if trail_sig:
                return trail_sig
            stagnant_sig = self._check_stagnant_exit(
                symbol, price, signal_time, pnl_pct, entry_price, entry_time
            )
            if stagnant_sig:
                return stagnant_sig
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

    def _check_peak_trailing_stop(
        self,
        symbol: str,
        price: float,
        signal_time: datetime,
        pnl_pct: float,
        entry_price: float,
        peak_price: float,
        trail_pct: float,
    ) -> SellSignal | None:
        """峰值浮盈达标后，按峰值价回撤比例止盈（不要求当前仍≥某浮盈）。"""
        if trail_pct >= 9000 or entry_price <= 0 or peak_price <= entry_price:
            return None
        peak_pnl_pct = (peak_price - entry_price) / entry_price * 100
        arm = self.risk.get("min_peak_arm_pct")
        if arm is None:
            arm = self.risk.get("min_trail_profit_pct", 0)
        min_peak_arm = float(arm or 0)
        if peak_pnl_pct < min_peak_arm:
            return None
        dd = (peak_price - price) / peak_price * 100
        if dd < trail_pct:
            return None
        return self._make_hard(
            symbol,
            price,
            signal_time,
            "SELL_TRAILING_STOP",
            pnl_pct,
            entry_price,
            extra=(
                f"峰值${peak_price:.6g} 峰值盈{peak_pnl_pct:+.1f}% "
                f"回撤{dd:.1f}%≥{trail_pct:g}%"
            ),
        )

    def _check_stagnant_exit(
        self,
        symbol: str,
        price: float,
        signal_time: datetime,
        pnl_pct: float,
        entry_price: float,
        entry_time: datetime,
    ) -> SellSignal | None:
        """僵尸单提前退出：持仓满 min_hold_hours 仍未达最低浮盈则平仓。

        实盘归因（2026-08~11）：45% 的交易以 SELL_TIME_STOP 离场、合计 -850 U，
        且亏损单持仓中位数 16h = max_hold 上限，而盈利单中位仅 4.7h。
        行情没来就提前释放仓位槽，而不是躺满 max_hold 慢慢流血。
        """
        cfg = self.risk.get("stagnant_exit", {})
        if not cfg.get("enabled"):
            return None
        min_hold = float(cfg.get("min_hold_hours", 8))
        max_pnl = float(cfg.get("max_pnl_pct", 1.0))
        held = signal_time - entry_time
        if held < timedelta(hours=min_hold):
            return None
        if pnl_pct >= max_pnl:
            return None
        return self._make_hard(
            symbol,
            price,
            signal_time,
            "SELL_STAGNANT",
            pnl_pct,
            entry_price,
            extra=f"持仓{held.total_seconds() / 3600:.1f}h 浮盈<{max_pnl:g}%",
        )

    def _check_ema_death_cross(
        self,
        symbol: str,
        daily_candles: list[Candle] | None,
        price: float,
        signal_time: datetime,
        pnl_pct: float,
        entry_price: float,
    ) -> SellSignal | None:
        cfg = self._ema_death
        if not cfg.get("enabled"):
            return None
        if not daily_candles or len(daily_candles) < 2:
            return None
        fast = int(cfg.get("fast_period", 20))
        slow = int(cfg.get("slow_period", 50))
        closes = np.array([c.close for c in daily_candles], dtype=float)
        interval = str(cfg.get("interval", "1d"))
        skip_forming = interval == "1d"
        if not detect_ema_death_cross(
            closes,
            fast_period=fast,
            slow_period=slow,
            skip_forming_bar=skip_forming,
        ):
            return None
        return self._make_hard(
            symbol,
            price,
            signal_time,
            "SELL_EMA_DEATH_CROSS",
            pnl_pct,
            entry_price,
            extra=f"日线收盘下穿EMA{slow}且EMA{fast}下穿EMA{slow}",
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
        *,
        close_pct: float = 100.0,
        level_key: str | None = None,
    ) -> SellSignal:
        reason = f"{alert_type} 盈亏{pnl_pct:+.1f}% 买入价${entry_price:.6g}"
        if extra:
            reason += f" {extra}"
        if close_pct < 99.9:
            reason += f" 平仓{close_pct:g}%"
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
                    "close_pct": close_pct,
                    "level_key": level_key,
                },
            ),
            price=price,
            reason=reason,
            signal_time=signal_time,
            hard_rule=True,
            close_pct=float(close_pct),
            level_key=level_key,
        )

    def updated_peak(self, position: dict[str, Any], price: float) -> float:
        return max(float(position["peak_price"]), price)
