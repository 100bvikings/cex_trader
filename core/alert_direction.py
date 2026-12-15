"""告警建议交易方向：由 alert_type（及可选持仓 side）推断。

- PUMP / RESONANCE / 上币 / 技术多 → 多
- SHORT_* / 技术空 → 空
- 离场类 → 平多 / 平空（需知道原仓方向；现货 SELL_* 默认平多）
"""

from __future__ import annotations

from typing import Any, Literal

AlertDirection = Literal["LONG", "SHORT", "EXIT_LONG", "EXIT_SHORT"]

_LABEL_ZH: dict[str, str] = {
    "LONG": "多",
    "SHORT": "空",
    "EXIT_LONG": "平多",
    "EXIT_SHORT": "平空",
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


def normalize_position_side(side: str | None) -> Literal["LONG", "SHORT"] | None:
    """把成交 side / 持仓 side / 单号前缀归一成 LONG|SHORT。"""
    if not side:
        return None
    s = str(side).strip().upper().replace("-", "_")
    if s in ("LONG", "BUY", "OPEN_LONG", "CLOSE_LONG"):
        return "LONG"
    if s in ("SHORT", "OPEN_SHORT", "CLOSE_SHORT"):
        return "SHORT"
    if s == "SELL":
        # 现货卖出 = 平多；合约开空不会用裸 SELL 记入 alert 方向
        return "LONG"
    if s.startswith("CLOSE_LONG") or s.startswith("OPEN_LONG") or s.startswith("BUY"):
        return "LONG"
    if s.startswith("CLOSE_SHORT") or s.startswith("OPEN_SHORT"):
        return "SHORT"
    if s.startswith("SELL"):
        return "LONG"
    return None


def side_from_order_no(order_no: str | None) -> Literal["LONG", "SHORT"] | None:
    if not order_no:
        return None
    return normalize_position_side(str(order_no))


def side_from_score_breakdown(breakdown: dict[str, Any] | None) -> Literal["LONG", "SHORT"] | None:
    if not isinstance(breakdown, dict):
        return None
    details = breakdown.get("details")
    if isinstance(details, dict) and details.get("side"):
        return normalize_position_side(str(details.get("side")))
    if breakdown.get("side"):
        return normalize_position_side(str(breakdown.get("side")))
    return None


def infer_alert_direction(
    alert_type: str | None,
    *,
    side: str | None = None,
    trade_order_no: str | None = None,
    score_breakdown: dict[str, Any] | None = None,
) -> AlertDirection | None:
    """返回 LONG / SHORT / EXIT_LONG / EXIT_SHORT；无法判断时 None。"""
    at = (alert_type or "").strip().upper()
    pos = (
        normalize_position_side(side)
        or side_from_score_breakdown(score_breakdown)
        or side_from_order_no(trade_order_no)
    )

    if at and _is_exit_type(at):
        if pos == "SHORT":
            return "EXIT_SHORT"
        if pos == "LONG":
            return "EXIT_LONG"
        # 现货卖出族默认平多；纯 FUT 离场缺 side 时不瞎猜成「平」
        if at.startswith("SELL_"):
            return "EXIT_LONG"
        return None

    if pos and not at:
        return pos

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
        return "EXIT_LONG"
    return None


def direction_label_zh(direction: str | None) -> str:
    if not direction:
        return "—"
    return _LABEL_ZH.get(str(direction).upper(), "—")


def alert_direction_fields(
    alert_type: str | None,
    *,
    side: str | None = None,
    trade_order_no: str | None = None,
    score_breakdown: dict[str, Any] | None = None,
) -> dict[str, Any]:
    direction = infer_alert_direction(
        alert_type,
        side=side,
        trade_order_no=trade_order_no,
        score_breakdown=score_breakdown,
    )
    return {
        "direction": direction,
        "direction_label": direction_label_zh(direction),
    }
