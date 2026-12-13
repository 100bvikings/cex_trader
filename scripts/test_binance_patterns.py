#!/usr/bin/env python3
"""Smoke tests for Binance-enriched K-line pattern detectors."""

from __future__ import annotations

from datetime import datetime, timezone

from core.models import Candle
from core.patterns.builtin import BUILTIN_PATTERNS
from api.pattern_catalog import PATTERN_META, list_patterns
from core.config import load_config


def _c(o: float, h: float, l: float, c: float) -> Candle:
    return Candle(
        open_time=datetime(2024, 1, 1, tzinfo=timezone.utc),
        open=o,
        high=h,
        low=l,
        close=c,
        volume=1.0,
        close_time=datetime(2024, 1, 1, tzinfo=timezone.utc),
        quote_volume=1.0,
        trades=1,
        taker_buy_volume=0.5,
        taker_buy_quote_volume=0.5,
    )


def test_registry_size():
    assert len(BUILTIN_PATTERNS) == 32
    assert len(PATTERN_META) == 32
    for pid in BUILTIN_PATTERNS:
        assert pid in PATTERN_META


def test_three_outside():
    up = [
        _c(10, 10.2, 9.5, 9.6),  # bear
        _c(9.5, 10.8, 9.4, 10.7),  # bull engulf
        _c(10.6, 11.2, 10.5, 11.1),  # higher close
    ]
    assert BUILTIN_PATTERNS["three_outside_up"].detect(up) is not None

    down = [
        _c(9.5, 10.2, 9.4, 10.1),  # bull
        _c(10.2, 10.3, 9.0, 9.1),  # bear engulf
        _c(9.2, 9.3, 8.7, 8.8),  # lower close
    ]
    assert BUILTIN_PATTERNS["three_outside_down"].detect(down) is not None


def test_three_methods():
    rising = [
        _c(10, 12, 9.9, 11.8),  # long bull
        _c(11.5, 11.6, 11.0, 11.1),
        _c(11.2, 11.4, 10.8, 10.9),
        _c(11.0, 11.3, 10.7, 10.8),
        _c(10.9, 12.5, 10.85, 12.3),  # breakout bull
    ]
    assert BUILTIN_PATTERNS["rising_three_methods"].detect(rising) is not None

    falling = [
        _c(12, 12.1, 10, 10.2),  # long bear
        _c(10.4, 10.8, 10.3, 10.6),
        _c(10.5, 10.9, 10.25, 10.7),
        _c(10.6, 10.85, 10.2, 10.5),
        _c(10.4, 10.5, 9.5, 9.6),  # breakdown bear
    ]
    assert BUILTIN_PATTERNS["falling_three_methods"].detect(falling) is not None


def test_catalog_lists_new():
    cfg = load_config("config.yaml")
    cat = list_patterns(cfg)
    assert cat["stats"]["total"] == 32
    ids = {x["id"] for x in cat["items"]}
    for pid in (
        "three_outside_up",
        "head_and_shoulders",
        "rising_flag",
        "ascending_triangle",
        "triple_bottom",
    ):
        assert pid in ids
    assert cat["stats"]["from_binance"] >= 20


if __name__ == "__main__":
    test_registry_size()
    test_three_outside()
    test_three_methods()
    test_catalog_lists_new()
    print("ok", len(BUILTIN_PATTERNS), "patterns")
