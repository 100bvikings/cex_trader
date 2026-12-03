#!/usr/bin/env python3
"""F3–F6 自测：funding、衰竭开空、手续费档位、live 骨架默认关。"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from core.futures_signals import check_short_exhaustion, note_pump_for_short
from trading.funding import funding_payment_usdt, should_settle_slot
from trading.futures_fees import futures_fee_rate
from trading.futures_paper import PaperFuturesExecutor
from trading.live_futures import LiveFuturesExecutor
from trading.wallets import DualWalletLedger


def main() -> None:
    # funding math
    assert abs(funding_payment_usdt(side="LONG", quantity=1, mark_price=100, funding_rate=0.01) - 1.0) < 1e-9
    assert abs(funding_payment_usdt(side="SHORT", quantity=1, mark_price=100, funding_rate=0.01) - (-1.0)) < 1e-9

    now = datetime(2026, 11, 30, 8, 1, tzinfo=timezone.utc)
    ok, key = should_settle_slot(now=now, last_settled_key=None)
    assert ok and key.endswith("T08")
    ok2, _ = should_settle_slot(now=now, last_settled_key=key)
    assert not ok2

    config = {
        "trading": {
            "futures_paper": {
                "enabled": True,
                "fee_rate": 0.0004,
                "maker_fee_rate": 0.0002,
                "taker_fee_rate": 0.0004,
                "funding_enabled": True,
                "default_leverage": 5,
                "fixed_margin_usdt": 50,
                "open_triggers": {
                    "long": {"enabled": False},
                    "short": {
                        "enabled": True,
                        "modes": ["exhaustion"],
                        "mode": "exhaustion",
                        "pump_alert_types": ["PUMP_USDT_M"],
                        "pump_lookback_hours": 6,
                        "min_pump_score": 50,
                        "pullback_pct": 8,
                    },
                },
            },
            "live": {"enabled": False, "usdt_m_enabled": False},
        },
        "binance": {"futures_base_url": "https://fapi.binance.com"},
    }
    assert futures_fee_rate(config, role="maker") == 0.0002
    assert futures_fee_rate(config, role="taker") == 0.0004

    live = LiveFuturesExecutor(config)
    assert live.enabled is False
    try:
        live.open_long("BTCUSDT", 0.001)
        raise AssertionError("live should refuse")
    except RuntimeError:
        pass

    store: dict = {}
    t0 = datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc)
    note_pump_for_short(
        store,
        symbol="XYZUSDT",
        price=100,
        score=70,
        signal_time=t0,
        alert_type="PUMP_USDT_M",
        config=config,
    )
    assert check_short_exhaustion(
        store, symbol="XYZUSDT", price=95, now=t0, config=config
    ) is None  # 5% < 8%
    intent = check_short_exhaustion(
        store,
        symbol="XYZUSDT",
        price=90,
        now=t0.replace(minute=30),
        config=config,
    )
    assert intent is not None and intent.side == "SHORT"

    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        wallets = DualWalletLedger(db, run_id="live", spot_initial=1000, futures_initial=0)
        fut = PaperFuturesExecutor(config, db, wallets, run_id="live")
        with db.session() as conn:
            wallets.init_if_needed(conn, spot_initial=1000, futures_initial=200)
            rec = fut.open_position(conn, symbol="BTCUSDT", side="LONG", price=100_000, margin_usdt=50)
            assert rec
            before = wallets.get("usdt_m")
            settled = fut.settle_funding(
                conn,
                rates={"BTCUSDT": 0.001},
                mark_prices={"BTCUSDT": 100_000},
                slot_key="20261130T08",
            )
            assert len(settled) == 1
            # LONG pays: notional 250 * 0.001 = 0.25
            assert abs(settled[0]["payment_usdt"] - 0.25) < 1e-6
            assert abs(wallets.get("usdt_m") - (before - 0.25)) < 1e-6
            pos = fut.get_open_positions()[0]
            assert float(pos["funding_paid_usdt"]) > 0

    print("OK: futures F3–F6 self-test passed")


if __name__ == "__main__":
    main()
