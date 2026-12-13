#!/usr/bin/env python3
"""满仓替换：盈利最低仓 + 更好分数才腾槽。"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from trading.position_slots import (
    ReplacePolicy,
    select_lowest_profit_position,
    should_replace_with_signal,
    try_free_slot_for_better_signal,
)
from trading.futures_paper import PaperFuturesExecutor
from trading.paper import PaperTradingExecutor
from trading.models import TradeSignal
from core.models import AlertLevel, ScoreBreakdown
from trading.wallets import DualWalletLedger


def test_select_lowest() -> None:
    positions = [
        {"id": 1, "symbol": "AAAUSDT", "entry_price": 100, "quantity": 1},
        {"id": 2, "symbol": "BBBUSDT", "entry_price": 100, "quantity": 1},
        {"id": 3, "symbol": "CCCUSDT", "entry_price": 100, "quantity": 1},
    ]
    marks = {"AAAUSDT": 110, "BBBUSDT": 95, "CCCUSDT": 102}  # BBB 最差
    picked = select_lowest_profit_position(positions, mark_prices=marks, market="spot")
    assert picked and picked[0]["symbol"] == "BBBUSDT"
    assert picked[1] < 0

    fut = [
        {"id": 1, "symbol": "XUSDT", "entry_price": 100, "quantity": 1, "position_side": "LONG"},
        {"id": 2, "symbol": "YUSDT", "entry_price": 100, "quantity": 1, "position_side": "SHORT"},
    ]
    # LONG@mark90 亏；SHORT@mark90 赚 → 选 LONG
    picked2 = select_lowest_profit_position(
        fut, mark_prices={"XUSDT": 90, "YUSDT": 90}, market="usdt_m"
    )
    assert picked2 and picked2[0]["symbol"] == "XUSDT"


def test_should_replace() -> None:
    pol = ReplacePolicy(enabled=True, min_new_score=58, score_edge=0)
    assert should_replace_with_signal(new_score=70, victim_entry_score=60, policy=pol)
    assert not should_replace_with_signal(new_score=50, victim_entry_score=40, policy=pol)
    assert not should_replace_with_signal(new_score=60, victim_entry_score=65, policy=pol)


def test_skip_deep_loss_replace() -> None:
    pol = ReplacePolicy(
        enabled=True, min_new_score=50, score_edge=0, max_victim_loss_pct=-1.5
    )
    # A 浮亏 -10% → 禁止替换
    victim = try_free_slot_for_better_signal(
        positions=[
            {"id": 1, "symbol": "A", "entry_price": 10, "quantity": 1},
            {"id": 2, "symbol": "B", "entry_price": 10, "quantity": 1},
        ],
        max_open=2,
        new_score=95,
        mark_prices={"A": 9, "B": 11},
        market="spot",
        policy=pol,
    )
    assert victim is None
    # 仅微亏 -1% → 允许
    victim2 = try_free_slot_for_better_signal(
        positions=[
            {"id": 1, "symbol": "A", "entry_price": 10, "quantity": 1},
            {"id": 2, "symbol": "B", "entry_price": 10, "quantity": 1},
        ],
        max_open=2,
        new_score=95,
        mark_prices={"A": 9.9, "B": 11},
        market="spot",
        policy=pol,
    )
    assert victim2 and victim2["symbol"] == "A"


def test_paper_spot_replace() -> None:
    config = {
        "trading": {
            "enabled": True,
            "mode": "paper",
            "buy_triggers": {"alert_levels": ["A", "S"], "alert_types": ["PUMP_SPOT"]},
            "replace_when_full": {"enabled": True, "min_new_score": 50, "score_edge": 0},
            "paper": {
                "initial_balance_usdt": 10000,
                "fixed_usdt": 100,
                "max_open_positions": 2,
                "fee_rate": 0.001,
            },
        }
    }
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        paper = PaperTradingExecutor(config, db, run_id="live")
        now = datetime.now(timezone.utc)

        def buy(sym: str, px: float, score: float):
            sig = TradeSignal(
                symbol=sym,
                market="spot",
                side="buy",
                price=px,
                alert_type="PUMP_SPOT",
                alert_level=AlertLevel.A,
                score=ScoreBreakdown(total=score),
                signal_time=now,
            )
            with db.session() as conn:
                return paper.on_buy_signal(sig, conn)

        assert buy("AAAUSDT", 100, 60)
        assert buy("BBBUSDT", 100, 55)
        assert len(paper.get_open_positions()) == 2
        # 满仓：新信号更好 → 应平掉当前浮盈更差的（同价则按顺序），开 CCC
        # 让 AAA 更差：用更高价买 CCC，manual close 用 peak；这里先手动改 peak
        for p in paper.get_open_positions():
            if p["symbol"] == "AAAUSDT":
                p["peak_price"] = 90  # 估算更差
            else:
                p["peak_price"] = 120
        rec = buy("CCCUSDT", 100, 80)
        assert rec is not None
        opens = {p["symbol"] for p in paper.get_open_positions()}
        assert "CCCUSDT" in opens
        assert "AAAUSDT" not in opens  # 盈利最低被替
        assert len(opens) == 2


def test_paper_futures_replace() -> None:
    config = {
        "trading": {
            "replace_when_full": {"enabled": True, "min_new_score": 50, "score_edge": 0},
            "futures_paper": {
                "enabled": True,
                "fixed_margin_usdt": 50,
                "default_leverage": 5,
                "max_open_positions": 2,
                "fee_rate": 0.0004,
            },
        },
        "binance": {"futures_base_url": "https://fapi.binance.com"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        wallets = DualWalletLedger(db, run_id="live", spot_initial=0, futures_initial=1000)
        fut = PaperFuturesExecutor(config, db, wallets, run_id="live")
        with db.session() as conn:
            wallets.init_if_needed(conn, spot_initial=0, futures_initial=1000)
            r1 = fut.open_position(conn, symbol="AAAUSDT", side="LONG", price=100, score=60)
            r2 = fut.open_position(conn, symbol="BBBUSDT", side="LONG", price=100, score=55)
            assert r1 and r2
            assert fut._open_count() == 2
            # 满仓更好信号：用更低标记价会让入场高的亏更多——这里同价替换分数更高者挤掉低分仓
            r3 = fut.open_position(conn, symbol="CCCUSDT", side="LONG", price=100, score=90)
            assert r3
            assert fut._open_count() == 2
            syms = {p["symbol"] for p in fut.get_open_positions()}
            assert "CCCUSDT" in syms


def main() -> None:
    test_select_lowest()
    test_should_replace()
    test_skip_deep_loss_replace()
    test_paper_spot_replace()
    test_paper_futures_replace()
    # helper smoke
    pol = ReplacePolicy(enabled=True, min_new_score=50, score_edge=0)
    victim = try_free_slot_for_better_signal(
        positions=[
            {"id": 1, "symbol": "A", "entry_price": 10, "quantity": 1},
            {"id": 2, "symbol": "B", "entry_price": 10, "quantity": 1},
        ],
        max_open=2,
        new_score=80,
        mark_prices={"A": 9, "B": 11},
        market="spot",
        policy=pol,
    )
    assert victim and victim["symbol"] == "A"
    print("OK: position slot replace self-test passed")


if __name__ == "__main__":
    main()
