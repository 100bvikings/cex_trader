#!/usr/bin/env python3
"""账户级熔断：当日亏损上限、连续亏损暂停、开仓入口拦截。"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.db import Database  # noqa: E402
from core.circuit_breaker import evaluate_breaker  # noqa: E402
from trading.futures_paper import PaperFuturesExecutor  # noqa: E402
from trading.wallets import DualWalletLedger  # noqa: E402

BJ = timezone(timedelta(hours=8))
CB = {"enabled": True, "daily_loss_limit_usdt": 50, "max_consecutive_losses": 4, "pause_hours": 6}


def _cfg(**cb: object) -> dict:
    return {
        "trading": {
            "mode": "paper",
            "circuit_breaker": {**CB, **cb},
            "futures_paper": {"fixed_margin_usdt": 100, "default_leverage": 5},
        }
    }


class Book:
    def __init__(self, cfg: dict) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "t.db")
        self.wallets = DualWalletLedger(self.db, run_id="live", futures_initial=10_000)
        self.fut = PaperFuturesExecutor(cfg, self.db, self.wallets, run_id="live")
        self.cfg = cfg

    def trade(self, at: datetime, pct: float, *, close_pct: float = 100.0) -> int:
        """开 500U 名义多单，按价格涨跌 pct% 平掉（含手续费）。"""
        with self.db.session() as conn:
            rec = self.fut.open_position(
                conn, symbol=f"S{at.timestamp():.0f}USDT", side="LONG", price=100.0,
                margin_usdt=100.0, signal_time=at - timedelta(minutes=30),
            )
            self.fut.close_position(
                conn, int(rec.position_id), price=100.0 * (1 + pct / 100),
                pct=close_pct, signal_time=at,
            )
            return int(rec.position_id)

    def status(self, now: datetime):
        with self.db.session() as conn:
            return evaluate_breaker(conn, self.cfg, run_id="live", now=now)


def test_disabled() -> None:
    b = Book(_cfg(enabled=False))
    now = datetime(2026, 12, 14, 12, tzinfo=BJ)
    for k in range(6):
        b.trade(now - timedelta(minutes=10 * (6 - k)), -5)
    assert not b.status(now).tripped


def test_daily_loss_limit() -> None:
    b = Book(_cfg(max_consecutive_losses=0))
    day = datetime(2026, 12, 14, 9, tzinfo=BJ)
    b.trade(day, -3)  # ≈ -15U
    b.trade(day + timedelta(hours=1), 2)
    s = b.status(day + timedelta(hours=2))
    assert not s.tripped and -10 < s.daily_pnl_usdt < 0
    b.trade(day + timedelta(hours=3), -6)  # ≈ -30U
    b.trade(day + timedelta(hours=4), -3)  # ≈ -15U
    s = b.status(day + timedelta(hours=5))
    assert s.tripped and s.kind == "daily_loss", s
    assert s.until == datetime(2026, 12, 15, tzinfo=BJ).isoformat()
    # 北京时间次日 0 点后自动解除（亏损算在前一天）
    assert not b.status(datetime(2026, 12, 15, 0, 1, tzinfo=BJ)).tripped


def test_consecutive_losses_pause_and_resume() -> None:
    b = Book(_cfg(daily_loss_limit_usdt=0))
    t0 = datetime(2026, 12, 14, 1, tzinfo=BJ)
    for k in range(3):
        b.trade(t0 + timedelta(hours=k), -1)
    assert not b.status(t0 + timedelta(hours=3)).tripped
    last = t0 + timedelta(hours=3)
    b.trade(last, -1)
    s = b.status(last + timedelta(minutes=5))
    assert s.tripped and s.kind == "consecutive_losses", s
    assert s.until == (last + timedelta(hours=6)).isoformat()
    after = last + timedelta(hours=7)
    assert not b.status(after).tripped
    # 恢复后重新计数：再亏一笔不立即熔断
    b.trade(after, -1)
    s = b.status(after + timedelta(minutes=1))
    assert not s.tripped and s.loss_streak == 1


def test_win_breaks_streak() -> None:
    b = Book(_cfg(daily_loss_limit_usdt=0))
    t0 = datetime(2026, 12, 14, 1, tzinfo=BJ)
    for k, pct in enumerate([-1, -1, -1, 1, -1, -1, -1]):
        b.trade(t0 + timedelta(hours=k), pct)
    s = b.status(t0 + timedelta(hours=8))
    assert not s.tripped and s.loss_streak == 3


def test_open_position_partial_not_counted() -> None:
    b = Book(_cfg(daily_loss_limit_usdt=0, max_consecutive_losses=1))
    t0 = datetime(2026, 12, 14, 1, tzinfo=BJ)
    b.trade(t0, -1, close_pct=50)
    assert not b.status(t0 + timedelta(minutes=1)).tripped


def test_open_flow_blocks_when_tripped() -> None:
    from backtest.dataset import Dataset, SymbolData
    from backtest.replay import StrategyReplay
    from core.models import Candle

    t0 = int(datetime(2026, 6, 1, tzinfo=timezone.utc).timestamp() * 1000)
    candles = [
        Candle(t0 + i * 300_000, 100, 100.5, 99.5, 100, 1, t0 + (i + 1) * 300_000 - 1, 1e6, 1, 0.5, 5e5)
        for i in range(20)
    ]
    ds = Dataset(
        spec={"dataset": {"months": ["2026-06"], "symbols": ["TESTUSDT"]}, "simulation": {"funding": False}},
        symbols={"TESTUSDT": SymbolData("TESTUSDT", candles)},
        checksums={},
        eval_start_ms=t0,
        eval_end_ms=t0 + 20 * 300_000,
    )
    rp = StrategyReplay(ds, config={"filters": {"usdt_m": {"include_symbols": []}}})
    rp.config.setdefault("trading", {})["circuit_breaker"] = dict(CB)
    rp.host.config = rp.config
    rp.run_id = rp.fut.run_id
    now = datetime(2026, 6, 1, 1, 0, tzinfo=timezone.utc)
    rp.rest.cursor_ms = t0 + 10 * 300_000
    with rp.db.session() as conn:
        rp.wallets.init_if_needed(conn, spot_initial=0.0, futures_initial=rp.initial)
        for k in range(4):
            at = now - timedelta(minutes=40 - k * 10)
            rec = rp.fut.open_position(
                conn, symbol=f"L{k}USDT", side="LONG", price=100.0, margin_usdt=100.0,
                signal_time=at - timedelta(minutes=5),
            )
            rp.fut.close_position(conn, int(rec.position_id), price=99.0, signal_time=at)

    def _open() -> bool:
        return rp.loop.run_until_complete(
            rp.open_flow.open_futures_intent(
                symbol="TESTUSDT", side="LONG", price=100.0, alert_type="FUT_TECH_LONG",
                reason="test", signal_time=now, score=80,
            )
        )

    assert _open() is False
    assert not any(p["symbol"] == "TESTUSDT" for p in rp.fut.get_open_positions())
    with rp.db.session() as conn:
        skip = conn.execute(
            "SELECT reason FROM strategy_events WHERE event_type='open_skip' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert skip and "账户熔断" in skip["reason"], skip
        assert rp.db.get_runtime_state(conn, "circuit_breaker:notified")

    rp.config["trading"]["circuit_breaker"]["enabled"] = False
    assert _open() is True
    rp.loop.close()


if __name__ == "__main__":
    test_disabled()
    test_daily_loss_limit()
    test_consecutive_losses_pause_and_resume()
    test_win_breaks_streak()
    test_open_position_partial_not_counted()
    test_open_flow_blocks_when_tripped()
    print("ok")
