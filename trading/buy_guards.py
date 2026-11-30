"""买入前置过滤 — RSI / 短周期过热等。"""

from __future__ import annotations

from core.models import PumpMetrics, ScoreBreakdown


def passes_buy_guards(
    metrics: PumpMetrics,
    score: ScoreBreakdown,
    buy_triggers: dict,
) -> tuple[bool, str]:
    """返回 (是否允许买入, 拒绝原因)。

    注意：max_rsi 对所有信号一视同仁，不设高分豁免。
    2026-08~11 实盘数据显示评分 ≥90 的豁免单止损率 33.6%（其余 15.3%），
    是最大单一亏损源，故移除 rsi_exempt_min_score / exclude_score_ranges 支持。
    """
    max_rsi = buy_triggers.get("max_rsi")
    if max_rsi is not None:
        rsi_val = score.details.get("rsi")
        if rsi_val is not None and float(rsi_val) > float(max_rsi):
            return False, f"RSI {float(rsi_val):.1f} > {max_rsi}"

    max_5m = buy_triggers.get("max_change_5m_pct")
    if max_5m is not None and metrics.change_5m_pct > float(max_5m):
        return False, f"5m 涨幅 {metrics.change_5m_pct:.1f}% > {max_5m}%"

    min_5m = buy_triggers.get("min_change_5m_pct")
    if min_5m is not None and metrics.change_5m_pct < float(min_5m):
        return False, f"5m 涨幅 {metrics.change_5m_pct:.1f}% < {min_5m}%"

    return True, ""
