"""Unit helpers for exchange liquidate lot sizing."""

from __future__ import annotations

from trading.live_spot import LiveSpotExecutor


def test_floor_to_step() -> None:
    assert LiveSpotExecutor._floor_to_step(1.239, 0.01) == 1.23
    assert LiveSpotExecutor._floor_to_step(0.009, 0.01) == 0.0
    assert abs(LiveSpotExecutor._floor_to_step(12.345678, 0.001) - 12.345) < 1e-9


if __name__ == "__main__":
    test_floor_to_step()
    print("ok")
