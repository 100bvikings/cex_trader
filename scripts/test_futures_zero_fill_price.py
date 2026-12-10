"""合约平仓 avgPrice=0 时必须回退 mark，禁止按 0 价记成 -500% 全亏。"""

from __future__ import annotations

from trading.live_futures import LiveFuturesExecutor


def _bare() -> LiveFuturesExecutor:
    fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
    fut.enabled = True
    return fut


def test_resolve_close_avg_uses_mark_when_avg_zero() -> None:
    fut = _bare()
    fut._parse_order = lambda order: (0.0, 100.0, 0.0)  # type: ignore[method-assign]
    out = fut._resolve_close_avg(
        {"orderId": 1, "avgPrice": "0", "executedQty": "100"},
        fallback_price=0.17256,
        symbol="POWERUSDT",
    )
    assert out is not None
    avg, filled, fee = out
    assert avg == 0.17256
    assert filled == 100.0
    assert fee == 0.0


def test_resolve_close_avg_keeps_real_avg() -> None:
    fut = _bare()
    fut._parse_order = lambda order: (0.18, 50.0, 0.1)  # type: ignore[method-assign]
    out = fut._resolve_close_avg(
        {"orderId": 2},
        fallback_price=0.17,
        symbol="POWERUSDT",
    )
    assert out == (0.18, 50.0, 0.1)


def test_resolve_close_avg_aborts_without_mark() -> None:
    fut = _bare()
    fut._parse_order = lambda order: (0.0, 10.0, 0.0)  # type: ignore[method-assign]
    assert (
        fut._resolve_close_avg({"orderId": 3}, fallback_price=0.0, symbol="X") is None
    )


def test_resolve_close_avg_aborts_empty_fill() -> None:
    fut = _bare()
    fut._parse_order = lambda order: (0.1, 0.0, 0.0)  # type: ignore[method-assign]
    assert (
        fut._resolve_close_avg({"orderId": 4}, fallback_price=1.0, symbol="X") is None
    )


if __name__ == "__main__":
    test_resolve_close_avg_uses_mark_when_avg_zero()
    test_resolve_close_avg_keeps_real_avg()
    test_resolve_close_avg_aborts_without_mark()
    test_resolve_close_avg_aborts_empty_fill()
    print("ok")
