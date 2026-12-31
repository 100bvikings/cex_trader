"""告警开仓必须先释放写锁；交易所已有仓时不能再加仓。"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from core.alert_manager import AlertManager
from core.models import Market, ScoreBreakdown
from core.resonance import ResonanceTracker
from live.services.scan import ScanService
from trading.live_futures import LiveFuturesExecutor


def _klines(n: int = 72) -> list[list]:
    rows = []
    price = 1.0
    for i in range(n):
        open_time = 1_700_000_000_000 + i * 4 * 60 * 60 * 1000
        close = price * 1.01
        rows.append(
            [
                open_time,
                str(price),
                str(close),
                str(price),
                str(close),
                "1000",
                open_time + 4 * 60 * 60 * 1000 - 1,
                "5000000",
                100,
                "600",
                "3000000",
                "0",
            ]
        )
        price = close
    return rows


class _Scoring:
    def score_buy(self, candles, metrics, market, alert_type="PUMP_USDT_M"):
        return ScoreBreakdown(momentum=45.0, total=55.0, details={})

    def level_from_score(self, score, *, s_grade: bool = False) -> str:
        return "B"


class _Rest:
    def get_klines(self, symbol, interval, market="usdt_m", limit=72):
        return _klines(limit)


class _Metrics:
    def score_leverage(self, symbol, cfg):
        return 50.0, {}


class _Paper:
    def get_balance(self) -> float:
        return 1000.0


class _Notify:
    def push_dashboard_event(self, payload) -> None:
        self.last = payload


def test_alert_commit_releases_lock_before_futures_open() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "trades.db"
        db = Database(db_path)
        alerts = AlertManager(
            {"alerts": {"cooldown_minutes": 30, "debug_log_c_level": True}},
            db,
            persist_cooldown=False,
        )
        alerts._debug_path = Path(tmp) / "c_signals.log"
        writes: list[str] = []

        class _OpenFlow:
            async def emit_buy_from_alert(self, conn, **kwargs) -> None:
                return None

            async def emit_futures_from_alert(self, conn, **kwargs) -> None:
                other = sqlite3.connect(db_path, timeout=0.2)
                try:
                    other.execute(
                        "INSERT INTO runtime_state(key, value_json, updated_at) VALUES (?, ?, ?)",
                        ("open_lock_probe", "1", "2026-12-31T00:00:00+00:00"),
                    )
                    other.commit()
                    writes.append("ok")
                finally:
                    other.close()

        host = SimpleNamespace(
            config={
                "runtime": {"gainer_scan": {"min_change_24h_pct": 5.0}},
                "pump": {},
                "trading": {"profit_management": {"sector_rotation": {"enabled": False}}},
                "scoring": {"dimensions": {"chip_leverage": {"usdt_m": {}}}},
                "alerts": {"notify_levels": []},
            },
            rest=_Rest(),
            scoring=_Scoring(),
            state=SimpleNamespace(sector_heat={}, stats={"alerts": 0}),
            futures_metrics=_Metrics(),
            resonance=ResonanceTracker(),
            db=db,
            alert_manager=alerts,
            exchange_router=None,
            paper=_Paper(),
            notify=_Notify(),
            open_flow=_OpenFlow(),
        )
        host._liquidity_skip_reason = lambda symbol, quote_volume_24h=None: None
        scan = ScanService(host)
        asyncio.run(
            scan.analyze_symbol(
                "POPCATUSDT",
                Market.USDT_M,
                0.0,
                quote_volume_24h=5_000_000,
                change_24h_pct=20.0,
                source="gainer",
            )
        )
        assert writes == ["ok"], writes


class _RiskClient:
    def __init__(self, rows) -> None:
        self.rows = rows
        self.orders = 0
        self.api_key = "k"
        self.api_secret = "s"

    def request(self, method, path, params=None, *, signed=False):
        if path == "/fapi/v2/positionRisk":
            if isinstance(self.rows, Exception):
                raise self.rows
            return self.rows
        if path == "/fapi/v1/order":
            self.orders += 1
            raise AssertionError("must not place another open")
        raise AssertionError(f"unexpected {method} {path}")


def _live(db: Database, client: _RiskClient) -> LiveFuturesExecutor:
    fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
    fut.db = db
    fut.run_id = "live"
    fut.enabled = True
    fut._client = client
    fut._positions = {}
    return fut


def test_open_skips_when_exchange_already_holds() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        client = _RiskClient(
            [
                {
                    "symbol": "POPCATUSDT",
                    "positionAmt": "18066",
                    "positionSide": "LONG",
                }
            ]
        )
        fut = _live(db, client)
        with db.session() as conn:
            rec = fut.open_position(
                conn, symbol="POPCATUSDT", side="LONG", price=0.03, margin_usdt=100
            )
        assert rec is None
        assert client.orders == 0


def test_open_skips_when_exchange_position_unknown() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "t.db")
        client = _RiskClient(RuntimeError("timeout"))
        fut = _live(db, client)
        with db.session() as conn:
            rec = fut.open_position(
                conn, symbol="POPCATUSDT", side="LONG", price=0.03, margin_usdt=100
            )
        assert rec is None
        assert client.orders == 0


if __name__ == "__main__":
    test_alert_commit_releases_lock_before_futures_open()
    test_open_skips_when_exchange_already_holds()
    test_open_skips_when_exchange_position_unknown()
    print("ok")
