"""Unit helpers for exchange liquidate lot sizing."""

from __future__ import annotations

from trading.live_spot import LiveSpotExecutor


def test_floor_to_step() -> None:
    assert LiveSpotExecutor._floor_to_step(1.239, 0.01) == 1.23
    assert LiveSpotExecutor._floor_to_step(0.009, 0.01) == 0.0
    assert abs(LiveSpotExecutor._floor_to_step(12.345678, 0.001) - 12.345) < 1e-9
    # 复现线上失败：未取整的持仓数量 → 按 step 下取整后可通过 LOT_SIZE
    assert LiveSpotExecutor._floor_to_step(345.0546, 1.0) == 345.0
    assert LiveSpotExecutor._floor_to_step(2456.3412, 0.1) == 2456.3
    assert LiveSpotExecutor._floor_to_step(274450.275, 1.0) == 274450.0
    assert LiveSpotExecutor._floor_to_step(66599999.33, 1.0) == 66599999.0
    assert LiveSpotExecutor._floor_to_step(303.831864, 0.001) == 303.831


if __name__ == "__main__":
    test_floor_to_step()
    print("ok")
