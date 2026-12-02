"""venues 注册表 / 描述符单测（不打真实余额）。"""

from __future__ import annotations

from exchanges.registry import list_venue_descriptors, venues_aggregate
from api.venues import build_venues_list


def test_list_venues_from_config() -> None:
    cfg = {
        "exchanges": {
            "best_price": True,
            "preference": ["binance", "okx", "bitget"],
            "binance": {"enabled": True},
            "okx": {"enabled": True, "demo": True},
            "bitget": {"enabled": True, "demo": True},
        },
        "binance": {},
        "trading": {"mode": "binance_demo"},
    }
    items = list_venue_descriptors(cfg)
    ids = [i["id"] for i in items]
    assert ids == ["binance", "okx", "bitget"]
    assert all(i["enabled"] for i in items)
    assert items[1]["demo"] is True
    payload = build_venues_list(cfg)
    assert payload["best_price"] is True
    assert len(payload["items"]) == 3


def test_aggregate() -> None:
    agg = venues_aggregate(
        [
            {"connected": True, "equity_usdt": 100, "spot_usdt": 80, "futures_usdt": 20},
            {"connected": True, "equity_usdt": 50, "spot_usdt": 50, "futures_usdt": 0},
            {"connected": False, "equity_usdt": None},
        ]
    )
    assert agg["connected"] == 2
    assert agg["equity_usdt"] == 150.0
    assert agg["spot_usdt"] == 130.0


if __name__ == "__main__":
    test_list_venues_from_config()
    test_aggregate()
    print("ok")
