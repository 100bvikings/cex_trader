#!/usr/bin/env python3
"""普通币安信号只做四个主流币；上币和股票永续不受名单限制。"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.symbol_universe import (  # noqa: E402
    futures_open_allowed,
    include_symbols,
    ordinary_signal_symbol_allowed,
)
from core.tradfi_stocks import set_stock_perp_symbols  # noqa: E402

CFG = {
    "filters": {
        "usdt_m": {
            "include_symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"],
        }
    }
}


def test_empty_allowlist_keeps_every_symbol() -> None:
    assert ordinary_signal_symbol_allowed({}, "DOGEUSDT")
    assert futures_open_allowed({}, "DOGEUSDT", "PUMP_USDT_M")


def test_ordinary_signals_only_four_majors() -> None:
    assert include_symbols(CFG) == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]
    for sym in ("BTCUSDT", "ethusdt", "SOLUSDT", "BNBUSDT"):
        assert ordinary_signal_symbol_allowed(CFG, sym), sym
        assert futures_open_allowed(CFG, sym, "PUMP_USDT_M"), sym
    assert not ordinary_signal_symbol_allowed(CFG, "DOGEUSDT")
    assert not futures_open_allowed(CFG, "POPCATUSDT", "FUT_TECH_LONG")
    assert not futures_open_allowed(CFG, "XRPUSDT", "RESONANCE")


def test_listing_manual_and_stocks_bypass_allowlist() -> None:
    set_stock_perp_symbols({"AAPLUSDT"})
    assert ordinary_signal_symbol_allowed(CFG, "AAPLUSDT")
    assert futures_open_allowed(CFG, "AAPLUSDT", "FUT_TECH_LONG")
    assert futures_open_allowed(CFG, "DIAUSDT", "UPBIT_LISTING")
    assert futures_open_allowed(CFG, "NEWUSDT", "LISTING_LIVE")
    assert futures_open_allowed(CFG, "DOGEUSDT", "MANUAL_OPEN")
    assert not futures_open_allowed(CFG, "DIAUSDT", "PUMP_USDT_M")


def test_live_config_is_majors_and_5m() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert include_symbols(cfg) == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]
    runtime = cfg["runtime"]
    assert runtime["buy_alert_kline_interval"] == "5m"
    assert runtime["buy_alert_confirm_interval"] == "5m"
    assert runtime["sell_alert_kline_interval"] == "5m"
    assert runtime["position_patrol_kline_interval"] == "5m"
    entry = cfg["trading"]["futures_paper"]["open_triggers"]["long"]["entry"]
    assert entry["chase_rsi_interval"] == "5m"
    assert entry["chase_change_interval"] == "5m"
    assert entry["structure_interval"] == "5m"
    assert entry["htf_confirm_interval"] == "5m"
    assert entry["require_htf_up"] is False
    assert int(entry["min_htf_bars_in_trend"]) == 0
    tech = cfg["trading"]["futures_paper"]["technical"]
    assert tech["interval"] == "5m"
    assert tech["intervals"] == ["5m"]
    assert tech["ma"]["triple_cross_long"] is False
    assert tech["ma"]["triple_cross_short"] is False
    assert cfg["trading"]["futures_paper"]["risk"]["ma_invalidation"]["interval"] == "5m"
    assert cfg["trading"]["mtf"]["trend_interval"] == "5m"
    assert cfg["trading"]["mtf"]["entry_interval"] == "5m"
    assert cfg["trading"]["futures_paper"]["stock_perps"]["enabled"] is True
    assert cfg["upbit"]["enabled"] is True
    assert cfg["upbit"]["open_futures"] is True


if __name__ == "__main__":
    test_empty_allowlist_keeps_every_symbol()
    test_ordinary_signals_only_four_majors()
    test_listing_manual_and_stocks_bypass_allowlist()
    test_live_config_is_majors_and_5m()
    print("ok")
