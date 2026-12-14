"""告警建议交易方向：由 alert_type 推断（多 / 空 / 平）。

告警本身是信号语义，不等于最终一定开仓：
- PUMP / RESONANCE / 上币 / 技术多 → 偏多
- SHORT_* / 技术空 → 偏空
- SELL_* / 止损止盈等离场类型 → 平仓（减仓/离场），不是新开空
"""

from __future__ import annotations

from typing import Any, Literal

AlertDirection = Literal["LONG", "SHORT", "EXIT"]

_LABEL_ZH: dict[str, str] = {
    "LONG": "多",
    "SHORT": "空",
    "EXIT": "平",
}

_LONG_EXACT = {
    "PUMP_USDT_M",
    "PUMP_SPOT",
    "RESONANCE",
    "UPBIT_LISTING",
    "LISTING_LIVE",
    "FUT_TECH_LONG",
    "FUT_SCALP_REBOUND",
}

_SHORT_EXACT = {
    "SHORT_SCORE_FOLLOW",
    "SHORT_EXHAUSTION",
    "FUT_TECH_SHORT",
    "FUT_SCALP_EXHAUST",
}

_EXIT_EXACT = {
    "MANUAL_CLOSE",
    "CLOSE_ALL",
    "STALE_CLEANUP",
    "DUST_SWEEP",
    "FUT_REPLACE_SLOT",
    "FUT_BACKTEST_END",
}

_EXIT_PREFIXES = (
    "SELL_",
    "FUT_STOP",
    "FUT_TAKE",
    "FUT_TRAILING",
    "FUT_BREAKEVEN",
    "FUT_TIME",
    "FUT_STALE",
    "FUT_CORE",
    "FUT_MA_",
    "FUT_PARTIAL",
    "FUT_SPIKE",
    "CLOSE_",
    "STALE_",
    "DUST_",
)


def _is_exit_type(at: str) -> bool:
    if at in _EXIT_EXACT:
        return True
    return any(at.startswith(p) for p in _EXIT_PREFIXES)


def infer_alert_direction(alert_type: str | None, *, side: str | None = None) -> AlertDirection | None:
    """返回 LONG / SHORT / EXIT；无法判断时 None。

    ``side`` 可选（LONG/SHORT/BUY/SELL）。离场类 alert_type 优先于 side。
    """
    at = (alert_type or "").strip().upper()
    if at and _is_exit_type(at):
        return "EXIT"

    if side:
        s = str(side).strip().upper()
        if s in ("LONG", "BUY"):
            return "LONG"
        if s == "SHORT":
            return "SHORT"
        if s == "SELL":
            return "EXIT"

    if not at:
        return None
    if at in _LONG_EXACT or at.startswith("UPBIT_"):
        return "LONG"
    if at in _SHORT_EXACT or at.startswith("SHORT_"):
        return "SHORT"
    if at.startswith("PUMP_") or at == "RESONANCE":
        return "LONG"
    if "LONG" in at:
        return "LONG"
    if "SHORT" in at:
        return "SHORT"
    if at.startswith("SELL"):
        return "EXIT"
    return None


def direction_label_zh(direction: str | None) -> str:
    if not direction:
        return "—"
    return _LABEL_ZH.get(str(direction).upper(), "—")


def alert_direction_fields(
    alert_type: str | None, *, side: str | None = None
) -> dict[str, Any]:
    direction = infer_alert_direction(alert_type, side=side)
    return {
        "direction": direction,
        "direction_label": direction_label_zh(direction),
    }
