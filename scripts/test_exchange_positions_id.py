"""Synthetic exchange position ids are stable negative ints."""

from __future__ import annotations

from api.exchange_positions import _synthetic_id


def test_synthetic_id_stable_and_negative() -> None:
    a = _synthetic_id("spot", "BTCUSDT")
    b = _synthetic_id("spot", "BTCUSDT")
    c = _synthetic_id("spot", "ETHUSDT")
    assert a == b
    assert a < 0
    assert a != c


if __name__ == "__main__":
    test_synthetic_id_stable_and_negative()
    print("ok")
