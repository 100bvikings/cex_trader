"""六维度评分引擎。"""

from __future__ import annotations

from typing import Any

import numpy as np

from core.indicators import macd, obv, rsi, volume_ratio, window_change
from core.models import Candle, Market, PumpMetrics, ScoreBreakdown
from core.patterns.builtin import detect_patterns


class ScoringEngine:
    def __init__(self, config: dict[str, Any]) -> None:
        self.cfg = config.get("scoring", config)
        self.indicators_cfg = config.get("indicators", {})

    def score_buy(
        self,
        candles: list[Candle],
        metrics: PumpMetrics,
        market: Market,
        *,
        alert_type: str = "PUMP_SPOT",
        catalyst_bonus: float = 0.0,
        is_new_listing: bool = False,
    ) -> ScoreBreakdown:
        weights = self.cfg["weights"][market.value]
        dim_cfg = self.cfg.get("dimensions", {})

        m = self._score_momentum(candles, metrics, market, dim_cfg.get("momentum", {}))
        vp = self._score_volume_price(candles, metrics, dim_cfg.get("volume_price", {}))
        tech, patterns = self._score_technical(candles, dim_cfg.get("technical", {}))
        chip = self._score_chip(candles, metrics, market, dim_cfg.get("chip_leverage", {}))
        cat = self._score_catalyst(alert_type, catalyst_bonus, is_new_listing, dim_cfg.get("catalyst", {}))
        flow = self._score_flow(candles, metrics, dim_cfg.get("flow", {}))

        bonuses = 0.0
        bonus_cfg = self.cfg.get("bonuses", {})
        n_windows = len(metrics.triggered_windows)
        if n_windows >= 2:
            bonuses += bonus_cfg.get("multi_window", 12) * (n_windows - 1)
        if "rolling_5m" in metrics.triggered_windows and "rolling_1m" in metrics.triggered_windows:
            bonuses += bonus_cfg.get("momentum_volume_sync", 8)

        penalties = min(tech.get("penalty", 0), 0)
        raw_total = (
            m * weights["momentum"]
            + vp * weights["volume_price"]
            + tech["score"] * weights["technical"]
            + chip * weights["chip_leverage"]
            + cat * weights["catalyst"]
            + flow * weights["flow"]
            + bonuses
        )
        pump_score = max(0.0, min(100.0, raw_total + penalties))
        # 入场质量：把「涨得猛」与「好买点」拆开；过热追高压分，健康早段抬分
        total, eq_delta, eq_notes = self._apply_entry_quality(
            pump_score,
            momentum=m,
            rsi=tech.get("rsi"),
            metrics=metrics,
        )

        return ScoreBreakdown(
            momentum=round(m, 1),
            volume_price=round(vp, 1),
            technical=round(tech["score"], 1),
            chip_leverage=round(chip, 1),
            catalyst=round(cat, 1),
            flow=round(flow, 1),
            penalties=round(penalties + min(0.0, eq_delta), 1),
            total=round(total, 1),
            details={
                "rsi": tech.get("rsi"),
                "macd_cross": tech.get("macd_cross"),
                "patterns": patterns,
                "alert_type": alert_type,
                "pump_score": round(pump_score, 1),
                "entry_quality_delta": round(eq_delta, 1),
                "entry_quality_notes": eq_notes,
            },
        )

    def score_sell(
        self,
        candles: list[Candle],
        metrics: PumpMetrics,
        market: Market,
    ) -> ScoreBreakdown:
        sell_cfg = self.cfg.get("sell", {})
        weights = sell_cfg.get("weights", {}).get(market.value, self.cfg["weights"][market.value])
        dim_cfg = self.cfg.get("dimensions", {})

        # 卖出：动量衰减、量价背离权重更高
        m = self._score_sell_momentum(candles, metrics, dim_cfg.get("momentum", {}))
        vp = self._score_sell_volume_price(candles, dim_cfg.get("volume_price", {}))
        tech, patterns = self._score_technical(candles, dim_cfg.get("technical", {}), sell_mode=True)
        chip = 0.0
        cat = 0.0
        flow = 0.0

        penalties = min(tech.get("penalty", 0), 0)
        raw_total = (
            m * weights["momentum"]
            + vp * weights["volume_price"]
            + tech["score"] * weights["technical"]
        )
        total = max(0.0, min(100.0, raw_total + penalties))

        return ScoreBreakdown(
            momentum=round(m, 1),
            volume_price=round(vp, 1),
            technical=round(tech["score"], 1),
            chip_leverage=chip,
            catalyst=cat,
            flow=flow,
            penalties=round(penalties, 1),
            total=round(total, 1),
            details={"patterns": patterns, "sell": True},
        )

    def level_from_score(self, score: ScoreBreakdown, *, s_grade: bool = False) -> str:
        if s_grade:
            return "S"
        if score.total >= self.cfg.get("strong_alert_min_score", 70):
            if score.momentum < self.cfg.get("momentum_min_for_a", 40):
                return "B"
            return "A"
        if score.total >= self.cfg.get("alert_min_score", 50):
            return "B"
        return "C"

    def sell_level_from_score(self, score: ScoreBreakdown) -> str:
        sell_cfg = self.cfg.get("sell", {})
        if score.total >= sell_cfg.get("strong_alert_min_score", 65):
            return "A"
        if score.total >= sell_cfg.get("alert_min_score", 45):
            return "B"
        return "C"

    def _score_momentum(
        self,
        candles: list[Candle],
        metrics: PumpMetrics,
        market: Market,
        cfg: dict[str, Any],
    ) -> float:
        max_scores = cfg.get("max_scores", {})
        score = 0.0
        pump_cfg = self._pump_thresholds(market)

        def map_score(change: float, threshold: float, cap: float) -> float:
            """涨幅刚过门槛时给足分；极端翻倍后衰减，避免「越疯越高分」。"""
            if threshold <= 0 or change <= 0:
                return 0.0
            ratio = change / threshold
            peak_at = float(cfg.get("momentum_peak_ratio", 1.6))
            fade_span = float(cfg.get("momentum_fade_span", 2.2))
            fade_floor = float(cfg.get("momentum_fade_floor", 0.45))
            if ratio <= 1.0:
                return cap * 0.6 * ratio
            if ratio <= peak_at:
                # 1→peak：升到满分
                return cap * (0.6 + 0.4 * (ratio - 1.0) / max(peak_at - 1.0, 1e-6))
            # 超过 peak：追高衰减
            fade = min(1.0, (ratio - peak_at) / max(fade_span, 1e-6))
            return cap * max(fade_floor, 1.0 - (1.0 - fade_floor) * fade)

        score += map_score(metrics.change_1m_pct, pump_cfg.get("rolling_1m", {}).get("min_price_change_pct", 3), max_scores.get("rolling_1m", 40))
        score += map_score(metrics.change_5m_pct, pump_cfg.get("rolling_5m", {}).get("min_price_change_pct", 8), max_scores.get("rolling_5m", 30))
        score += map_score(metrics.change_15m_pct, pump_cfg.get("kline_15m", {}).get("min_price_change_pct", 15), max_scores.get("kline_15m", 20))

        if metrics.change_5m_pct > 0 and metrics.change_1m_pct > 0:
            avg_5m = metrics.change_5m_pct / max(1, 1)
            accel_ratio = cfg.get("acceleration_ratio", 2.0)
            accel = metrics.change_1m_pct / max(avg_5m, 0.01)
            if accel_ratio <= accel <= accel_ratio * 1.8:
                score += max_scores.get("acceleration", 10)
            elif accel > accel_ratio * 1.8:
                # 过猛加速偏追高，少给或不给
                score += max_scores.get("acceleration", 10) * 0.3

        return min(100.0, score)

    def _pump_thresholds(self, market: Market) -> dict[str, Any]:
        # injected via instance in runner; fallback empty
        return getattr(self, "_pump_cfg", {}).get(market.value, {})

    def set_pump_config(self, pump_cfg: dict[str, Any]) -> None:
        self._pump_cfg = pump_cfg

    def _apply_entry_quality(
        self,
        pump_score: float,
        *,
        momentum: float,
        rsi: float | None,
        metrics: PumpMetrics,
    ) -> tuple[float, float, list[str]]:
        """把泵动力分数校准为入场质量分。

        目标曲线（主轴）：旧 ~60 → ~95-100，旧 ~100 → ~60。
        再用 RSI / 短时延伸做小幅微调，避免惩罚叠加把追高分砸穿。
        """
        eq = self.cfg.get("entry_quality") or {}
        if not eq.get("enabled", True):
            return pump_score, 0.0, []

        notes: list[str] = []
        # 1) 主轴重映射：把「涨得猛」扭成「好不好买」
        remapped = self._remap_pump_to_entry(pump_score, eq)
        if abs(remapped - pump_score) >= 0.05:
            notes.append(f"remap{remapped - pump_score:+.0f}")

        delta = remapped - pump_score
        tweak = 0.0

        # 2) RSI 轻量微调（有上限，避免砸穿主轴 ~60 目标）
        if rsi is not None:
            ideal_lo = float(eq.get("rsi_ideal_low", 45))
            ideal_hi = float(eq.get("rsi_ideal_high", 65))
            if ideal_lo <= rsi <= ideal_hi:
                d = float(eq.get("rsi_ideal_bonus", 6))
                tweak += d
                notes.append(f"rsi_ideal{d:+.0f}")
            hot_start = float(eq.get("rsi_hot_start", 72))
            hot_full = float(eq.get("rsi_hot_full", 88))
            hot_pen = float(eq.get("rsi_hot_penalty", -8))
            if rsi >= hot_start:
                t = min(1.0, (rsi - hot_start) / max(hot_full - hot_start, 1e-6))
                d = hot_pen * t
                tweak += d
                notes.append(f"rsi_hot{d:+.0f}")

        # 3) 短时已大幅延伸
        chg1h = float(getattr(metrics, "change_1h_pct", 0) or 0)
        soft = float(eq.get("change_1h_soft", 8))
        hard = float(eq.get("change_1h_hard", 22))
        pen = float(eq.get("change_1h_penalty", -6))
        if chg1h > soft:
            t = min(1.0, (chg1h - soft) / max(hard - soft, 1e-6))
            d = pen * t
            tweak += d
            notes.append(f"ext_1h{d:+.0f}")

        chg24 = float(getattr(metrics, "change_24h_pct", 0) or 0)
        soft24 = float(eq.get("change_24h_soft", 18))
        hard24 = float(eq.get("change_24h_hard", 45))
        pen24 = float(eq.get("change_24h_penalty", -5))
        if chg24 > soft24:
            t = min(1.0, (chg24 - soft24) / max(hard24 - soft24, 1e-6))
            d = pen24 * t
            tweak += d
            notes.append(f"ext_24h{d:+.0f}")

        # 4) 动量维度过热轻罚
        mom_soft = float(eq.get("momentum_soft", 72))
        mom_hard = float(eq.get("momentum_hard", 95))
        mom_pen = float(eq.get("momentum_chase_penalty", -5))
        if momentum > mom_soft:
            t = min(1.0, (momentum - mom_soft) / max(mom_hard - mom_soft, 1e-6))
            d = mom_pen * t
            tweak += d
            notes.append(f"mom_chase{d:+.0f}")

        tweak_lo = float(eq.get("tweak_floor", -12))
        tweak_hi = float(eq.get("tweak_ceiling", 8))
        if tweak < tweak_lo or tweak > tweak_hi:
            notes.append(f"tweak_clamp{tweak:+.0f}->{max(tweak_lo, min(tweak_hi, tweak)):+.0f}")
            tweak = max(tweak_lo, min(tweak_hi, tweak))
        delta += tweak

        total = max(0.0, min(100.0, pump_score + delta))
        return total, delta, notes

    def _remap_pump_to_entry(self, pump_score: float, eq: dict[str, Any]) -> float:
        """分段映射泵动力 → 入场质量主轴。

        默认锚点：50→68, 60→96, 70→88, 80→72, 90→62, 100→58。
        """
        anchors = eq.get("remap_anchors") or [
            [0, 0],
            [40, 48],
            [50, 68],
            [60, 96],
            [70, 88],
            [80, 72],
            [90, 62],
            [100, 58],
        ]
        pts = [(float(a[0]), float(a[1])) for a in anchors]
        pts.sort(key=lambda x: x[0])
        if not pts:
            return pump_score
        if pump_score <= pts[0][0]:
            return pts[0][1]
        if pump_score >= pts[-1][0]:
            return pts[-1][1]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= pump_score <= x1:
                t = (pump_score - x0) / max(x1 - x0, 1e-6)
                return y0 + (y1 - y0) * t
        return pump_score

    def _score_volume_price(
        self,
        candles: list[Candle],
        metrics: PumpMetrics,
        cfg: dict[str, Any],
    ) -> float:
        score = 0.0
        tiers = cfg.get("volume_ratio_tiers", [2, 3, 5])
        tier_scores = cfg.get("volume_ratio_scores", [15, 25, 35])
        vr = metrics.volume_ratio_5m
        for t, s in zip(reversed(tiers), reversed(tier_scores)):
            if vr >= t:
                score += s
                break

        if metrics.change_5m_pct > 0 and vr >= 1.0:
            score += 15
        elif metrics.change_5m_pct > 0 and vr < 0.8:
            score -= 15

        if candles:
            last = candles[-1]
            if last.volume > 0:
                buy_ratio = last.taker_buy_volume / last.volume
                bull = cfg.get("taker_buy_ratio_bullish", 0.55)
                bear = cfg.get("taker_buy_ratio_bearish", 0.45)
                if buy_ratio >= bull:
                    score += 20
                elif buy_ratio <= bear:
                    score -= 10

        obv_vals = obv(candles)
        lookback = cfg.get("obv_lookback", 6)
        if len(obv_vals) >= lookback:
            if obv_vals[-1] > obv_vals[-lookback]:
                score += 15

        return max(0.0, min(100.0, score))

    def _score_technical(
        self,
        candles: list[Candle],
        cfg: dict[str, Any],
        *,
        sell_mode: bool = False,
    ) -> tuple[dict[str, Any], list[str]]:
        score = 0.0
        penalty = 0.0
        patterns_hit: list[str] = []
        if len(candles) < 20:
            return {"score": score, "penalty": penalty, "rsi": None, "macd_cross": False}, patterns_hit

        closes = np.array([c.close for c in candles])
        rsi_period = self.indicators_cfg.get("rsi_period", 14)
        rsi_vals = rsi(closes, rsi_period)
        cur_rsi = float(rsi_vals[-1]) if not np.isnan(rsi_vals[-1]) else None

        macd_cfg = self.indicators_cfg.get("macd", [12, 26, 9])
        macd_line, signal_line, hist = macd(closes, *macd_cfg)
        macd_cross = False
        if len(hist) >= 3 and not np.isnan(hist[-1]) and not np.isnan(hist[-2]):
            if hist[-2] <= 0 < hist[-1]:
                macd_cross = True
                score += 15 if not sell_mode else -15
            if hist[-1] > hist[-2] > hist[-3]:
                score += 10 if not sell_mode else -10
            if hist[-2] >= 0 > hist[-1]:
                macd_cross = True
                score += 15 if sell_mode else -15

        if cur_rsi is not None:
            rsi_above = cfg.get("penalty_rsi_above", 85)
            rsi_penalty = cfg.get("penalty_rsi_above_points", -20)
            if sell_mode:
                if cur_rsi >= 70:
                    score += 15
                if cur_rsi > rsi_above:
                    penalty += rsi_penalty * 0.5
            else:
                # 买入：中位 RSI 加分，过热扣分（历史 RSI50-60 最稳、80+ 止损率高）
                ideal_lo = float(cfg.get("rsi_ideal_low", 45))
                ideal_hi = float(cfg.get("rsi_ideal_high", 65))
                if ideal_lo <= cur_rsi <= ideal_hi:
                    score += float(cfg.get("rsi_ideal_bonus", 12))
                elif cur_rsi > rsi_above:
                    penalty += rsi_penalty
                elif cur_rsi >= 70:
                    score -= float(cfg.get("rsi_hot_score_cut", 12))
                elif cur_rsi < 35:
                    score += 4  # 略超卖承接，轻加分

        ema_periods = self.indicators_cfg.get("ema", [20, 50])
        if len(closes) >= max(ema_periods):
            from core.indicators import ema

            e20 = ema(closes, ema_periods[0])[-1]
            e50 = ema(closes, ema_periods[1])[-1]
            price = closes[-1]
            if price > e20 > e50:
                score += 15 if not sell_mode else -10
            elif price < e20:
                score += 10 if sell_mode else 0

        pat_cfg = cfg.get("patterns", {})
        if pat_cfg.get("enabled", True):
            active = pat_cfg.get("active", [])
            scores_map = pat_cfg.get("scores", {})
            params_map = pat_cfg.get("params", {})
            for p in detect_patterns(candles, active, scores_map, params_map):
                patterns_hit.append(p.pattern_id)
                if sell_mode:
                    if p.direction == "bear":
                        score += abs(p.score)
                    else:
                        score -= abs(p.score) * 0.5
                else:
                    score += p.score

        return {
            "score": max(0.0, score),
            "penalty": penalty,
            "rsi": cur_rsi,
            "macd_cross": macd_cross,
        }, patterns_hit

    def _score_chip(
        self,
        candles: list[Candle],
        metrics: PumpMetrics,
        market: Market,
        cfg: dict[str, Any],
    ) -> float:
        score = 50.0  # 回测无 aggTrade 时用中性基线
        if market == Market.SPOT and candles:
            last = candles[-1]
            if last.quote_volume > 0:
                buy_q = last.taker_buy_quote_volume / last.quote_volume
                if buy_q > 0.6:
                    score += 20
                elif buy_q < 0.4:
                    score -= 10
        return max(0.0, min(100.0, score))

    def _score_catalyst(
        self,
        alert_type: str,
        bonus: float,
        is_new_listing: bool,
        cfg: dict[str, Any],
    ) -> float:
        if alert_type in cfg.get("s_grade_triggers", []):
            return 100.0
        score = bonus
        if is_new_listing:
            score += cfg.get("new_listing_bonus", 35)
        return min(100.0, score)

    def _score_flow(self, candles: list[Candle], metrics: PumpMetrics, cfg: dict[str, Any]) -> float:
        score = 0.0
        if metrics.change_24h_pct > 20:
            score += 10
        if metrics.volume_ratio_5m >= 3:
            score += 15
        if candles and candles[-1].trades > 0:
            avg_trades = sum(c.trades for c in candles[-12:]) / min(12, len(candles))
            if candles[-1].trades > avg_trades * 2:
                score += 10
        return min(100.0, score)

    def _score_sell_momentum(self, candles: list[Candle], metrics: PumpMetrics, cfg: dict[str, Any]) -> float:
        score = 0.0
        if metrics.change_5m_pct < 0:
            score += min(40, abs(metrics.change_5m_pct) * 3)
        if metrics.change_1m_pct < 0:
            score += min(30, abs(metrics.change_1m_pct) * 4)
        if metrics.change_5m_pct > 0 and metrics.change_1m_pct < metrics.change_5m_pct * 0.3:
            score += 15  # 加速度衰减
        return min(100.0, score)

    def _score_sell_volume_price(self, candles: list[Candle], cfg: dict[str, Any]) -> float:
        score = 0.0
        if len(candles) < 2:
            return score
        last, prev = candles[-1], candles[-2]
        price_up = last.close > prev.close
        vol_down = last.volume < prev.volume
        if price_up and vol_down:
            score += 25
        if last.close < prev.close and last.volume > prev.volume:
            score += 20
        return min(100.0, score)
