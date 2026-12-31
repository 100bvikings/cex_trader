"""Pump analyze must save resonance and reach alert emit."""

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


class _OpenFlow:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def emit_buy_from_alert(self, conn, **kwargs) -> None:
        self.calls.append("buy")

    async def emit_futures_from_alert(self, conn, **kwargs) -> None:
        self.calls.append("futures")
        other = sqlite3.connect(self.db_path, timeout=0.2)
        try:
            other.execute(
                "INSERT INTO runtime_state(key, value_json, updated_at) VALUES (?, ?, ?)",
                ("scan_lock_probe", "1", "2026-12-31T00:00:00+00:00"),
            )
            other.commit()
        finally:
            other.close()


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "trades.db")
        alerts = AlertManager(
            {"alerts": {"cooldown_minutes": 30, "debug_log_c_level": True}},
            db,
            persist_cooldown=False,
        )
        alerts._debug_path = Path(tmp) / "c_signals.log"
        db_path = Path(tmp) / "trades.db"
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
        host.open_flow.db_path = db_path
        host._liquidity_skip_reason = lambda symbol, quote_volume_24h=None: None

        scan = ScanService(host)
        asyncio.run(
            scan.analyze_symbol(
                "FRAXUSDT",
                Market.USDT_M,
                0.0,
                quote_volume_24h=5_000_000,
                change_24h_pct=20.0,
                source="gainer",
            )
        )

        assert host.state.stats["alerts"] == 1, host.state.stats
        assert host.open_flow.calls == ["buy", "futures"], host.open_flow.calls
        with db.session() as conn:
            row = conn.execute(
                "SELECT symbol, alert_level, score FROM alert_log ORDER BY id DESC LIMIT 1"
            ).fetchone()
            saved = db.get_runtime_state(conn, "resonance_pending")
            probe = db.get_runtime_state(conn, "scan_lock_probe")
        assert probe == 1 or probe == "1", probe
        assert row is not None, "alert_log stayed empty"
        assert row["symbol"] == "FRAXUSDT"
        assert row["alert_level"] == "B"
        assert float(row["score"]) == 55.0
        pending = (saved or {}).get("pending") or {}
        assert "FRAX" in pending and "usdt_m" in pending["FRAX"], pending
        print("test_scan_analyze_emit: OK")


if __name__ == "__main__":
    main()
