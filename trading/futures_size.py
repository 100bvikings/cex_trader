"""合约开仓名义价值硬性上下限。"""

from __future__ import annotations

from typing import Any


def futures_notional_bounds(config: dict[str, Any] | None) -> tuple[float, float]:
    """返回 (min_notional_usdt, max_notional_usdt)，默认 100 / 500。"""
    fut = ((config or {}).get("trading") or {}).get("futures_paper") or {}
    min_n = float(fut.get("min_notional_usdt", 100) or 100)
    max_n = float(fut.get("max_notional_usdt", 500) or 500)
    if min_n < 0:
        min_n = 0.0
    if max_n < 0:
        max_n = 0.0
    if max_n > 0 and min_n > max_n:
        min_n = max_n
    return min_n, max_n


def apply_futures_notional_bounds(
    *,
    margin_usdt: float,
    leverage: int,
    min_notional_usdt: float,
    max_notional_usdt: float,
) -> tuple[float, float] | None:
    """按名义硬限调整保证金。

    - 名义 > max → 下调保证金使名义 = max
    - 下调后名义仍 < min → 拒绝开仓（返回 None）
    - 返回 (margin_usdt, notional_usdt)
    """
    lev = max(1, int(leverage or 1))
    margin = float(margin_usdt)
    if margin <= 0:
        return None
    notional = margin * lev
    max_n = float(max_notional_usdt or 0)
    min_n = float(min_notional_usdt or 0)
    if max_n > 0 and notional > max_n + 1e-9:
        notional = max_n
        margin = notional / lev
    if min_n > 0 and notional + 1e-9 < min_n:
        return None
    return margin, notional
