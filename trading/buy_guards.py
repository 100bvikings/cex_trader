"""买入前置过滤 — RSI / 短周期过热等。"""

from __future__ import annotations

from core.models import PumpMetrics, ScoreBreakdown


def _score_in_excluded_ranges(total: float, buy_triggers: dict) -> tuple[bool, str]:
    for raw in buy_triggers.get("exclude_score_ranges") or []:
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            continue
        lo, hi = float(raw[0]), float(raw[1])
        if lo <= total < hi:
            return True, f"score {total:.1f} in excluded range [{lo}, {hi})"
    return False, ""


def passes_buy_guards(
    metrics: PumpMetrics,
    score: ScoreBreakdown,
    buy_triggers: dict,
) -> tuple[bool, str]:
    """返回 (是否允许买入, 拒绝原因)。"""
    excluded, reason = _score_in_excluded_ranges(score.total, buy_triggers)
    if excluded:
        return False, reason

    max_rsi = buy_triggers.get("max_rsi")
    if max_rsi is not None:
        rsi_val = score.details.get("rsi")
        if rsi_val is not None and float(rsi_val) > float(max_rsi):
            exempt = buy_triggers.get("rsi_exempt_min_score")
            if exempt is None or score.total < float(exempt):
                return False, f"RSI {float(rsi_val):.1f} > {max_rsi}"

    max_5m = buy_triggers.get("max_change_5m_pct")
    if max_5m is not None and metrics.change_5m_pct > float(max_5m):
        return False, f"5m 涨幅 {metrics.change_5m_pct:.1f}% > {max_5m}%"

    min_5m = buy_triggers.get("min_change_5m_pct")
    if min_5m is not None and metrics.change_5m_pct < float(min_5m):
        return False, f"5m 涨幅 {metrics.change_5m_pct:.1f}% < {min_5m}%"

    return True, ""
