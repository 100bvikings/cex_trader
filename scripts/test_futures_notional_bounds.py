#!/usr/bin/env python3
"""合约开仓名义硬性上下限（100–500U）。"""

from __future__ import annotations

from trading.futures_size import apply_futures_notional_bounds, futures_notional_bounds


def test_defaults() -> None:
    lo, hi = futures_notional_bounds({})
    assert lo == 100.0 and hi == 500.0
    lo, hi = futures_notional_bounds(
        {"trading": {"futures_paper": {"min_notional_usdt": 100, "max_notional_usdt": 500}}}
    )
    assert lo == 100.0 and hi == 500.0


def test_clamp_max() -> None:
    # 200 保证金 × 5x = 1000 → 压到 500，保证金变 100
    out = apply_futures_notional_bounds(
        margin_usdt=200, leverage=5, min_notional_usdt=100, max_notional_usdt=500
    )
    assert out is not None
    margin, notional = out
    assert abs(notional - 500.0) < 1e-9
    assert abs(margin - 100.0) < 1e-9


def test_reject_below_min() -> None:
    # 10 × 5 = 50 < 100 → 拒绝
    assert (
        apply_futures_notional_bounds(
            margin_usdt=10, leverage=5, min_notional_usdt=100, max_notional_usdt=500
        )
        is None
    )


def test_pass_in_range() -> None:
    out = apply_futures_notional_bounds(
        margin_usdt=40, leverage=5, min_notional_usdt=100, max_notional_usdt=500
    )
    assert out is not None
    margin, notional = out
    assert abs(notional - 200.0) < 1e-9
    assert abs(margin - 40.0) < 1e-9


def test_edge_exact_min() -> None:
    out = apply_futures_notional_bounds(
        margin_usdt=20, leverage=5, min_notional_usdt=100, max_notional_usdt=500
    )
    assert out is not None
    assert abs(out[1] - 100.0) < 1e-9


if __name__ == "__main__":
    test_defaults()
    test_clamp_max()
    test_reject_below_min()
    test_pass_in_range()
    test_edge_exact_min()
    print("ok")
