"""Upbit 上币告警发出路径：告警正常落库，开仓记账不被锁，同一公告只下单一次。"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.db import Database
from core.alert_manager import AlertManager
from core.upbit_listing import UpbitListingEvent
from core.upbit_x import UpbitXListingDetector
from exchanges import ExchangeId, MarketKind
from exchanges.router import RouteDecision
from exchanges.types import Quote
from live.services.listing import ListingService
from live.services.open_flow import OpenFlowService
from trading.futures_paper import PaperFuturesExecutor
from trading.wallets import DualWalletLedger


class _FastLockDatabase(Database):
    """写锁冲突立即报错，不必等 5 秒超时。"""

    def _connect(self) -> sqlite3.Connection:
        conn = super()._connect()
        conn.execute("PRAGMA busy_timeout=50")
        return conn


@contextmanager
def _env(*, force_open: bool = True):
    with tempfile.TemporaryDirectory() as tmp:
        db = _FastLockDatabase(Path(tmp) / "t.db")
        config = {
            "upbit": {
                "enabled": True,
                "telegram_alert": True,
                "max_force_open_age_seconds": 7200,
                "seen_path": str(Path(tmp) / "seen.json"),
                "x": {"enabled": True, "seen_path": str(Path(tmp) / "seen_x.json")},
            },
            "pump": {},
            "trading": {
                "futures_paper": {
                    "enabled": True,
                    "initial_balance_usdt": 2000,
                    "default_leverage": 5,
                    "fixed_margin_usdt": 50,
                    "max_open_positions": 10,
                }
            },
        }
        host = MagicMock()
        host.config = config
        host.db = db
        host.alert_manager = AlertManager(config, db, persist_cooldown=False)
        wallets = DualWalletLedger(db, run_id="live", futures_initial=2000)
        host.futures_paper = PaperFuturesExecutor(config, db, wallets, run_id="live")
        host.state = SimpleNamespace(stats={"alerts": 0}, volume_cache={}, sector_heat={})
        host.signal_sources.wants_force_open.return_value = force_open
        host.exchange_router.availability.return_value = []
        host.exchange_router.pick_entry.side_effect = lambda base, market: RouteDecision(
            exchange=ExchangeId.BINANCE,
            market=market,
            quote=Quote(
                exchange=ExchangeId.BINANCE,
                market=MarketKind.USDT_M,
                base=base,
                native_symbol=f"{base}USDT",
                last=1.0,
                bid=1.0,
                ask=1.0,
            ),
            reason="test",
        )
        host.paper.get_balance.return_value = 1000.0
        host.rest.get_futures_mark_price.return_value = 1.0
        host.listings = ListingService(host)
        host.open_flow = OpenFlowService(host)
        with patch("live.services.listing.send_telegram") as send, patch(
            "live.services.listing.attach_venue_to_signal"
        ), patch("live.services.listing.notify_signal"):
            host.send = send
            yield host


def _event(*, age_seconds: float = 30, notice_id: str = "tg:2381", base: str = "DIA", shift: float = 0) -> UpbitListingEvent:
    now = datetime.now(timezone.utc) + timedelta(seconds=shift)
    return UpbitListingEvent(
        notice_id=notice_id,
        base=base,
        title=f"[TELEGRAM] [거래] 코인({base}) 신규 거래지원 안내",
        url=f"https://t.me/upbit_news/{notice_id}",
        detected_at=now,
        published_at=now - timedelta(seconds=age_seconds),
    )


def _rows(host, table: str) -> list[dict]:
    with host.db.session() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]


def _emit(host, *events: UpbitListingEvent, svc: ListingService | None = None) -> None:
    asyncio.run((svc or host.listings).emit_upbit_notice(list(events)))


def _count_opens(host, *, error: Exception | None = None) -> list[str]:
    calls: list[str] = []

    async def _open(*_a, base, **_k):
        calls.append(base)
        if error:
            raise error
        return True

    host.listings.upbit_open_routed = _open
    return calls


def test_emit_upbit_notice_sends_alert() -> None:
    with _env(force_open=False) as host:
        calls = _count_opens(host)
        _emit(host, _event())
        assert host.send.call_count == 1
        (alert,) = _rows(host, "alert_log")
        assert alert["alert_type"] == "UPBIT_LISTING"
        assert alert["symbol"] == "DIAUSDT"
        assert calls == []


def test_stale_listing_alerts_without_force_open() -> None:
    with _env() as host:
        calls = _count_opens(host)
        _emit(host, _event(age_seconds=8000))
        assert len(_rows(host, "alert_log")) == 1
        assert calls == []


def test_open_is_recorded_and_linked_through_real_open_flow() -> None:
    """回归：外层事务持有写锁时，下单后的记账会 database is locked。"""
    with _env() as host:
        _emit(host, _event(), _event(base="GEN"))
        assert [p["symbol"] for p in _rows(host, "positions")] == ["DIAUSDT", "GENUSDT"]
        alerts = _rows(host, "alert_log")
        assert len(alerts) == 2
        assert all(a["trade_order_no"] for a in alerts)
        host.notify.notify_risk.assert_not_called()


def test_binance_listing_open_is_recorded() -> None:
    with _env() as host:
        ev = SimpleNamespace(
            symbol="NEWUSDT",
            market="usdt_m",
            event_type="LISTING_LIVE",
            detected_at=datetime.now(timezone.utc),
            title="NEW",
            url="",
        )
        asyncio.run(host.listings.emit_listing(ev))
        assert [p["symbol"] for p in _rows(host, "positions")] == ["NEWUSDT"]
        assert _rows(host, "alert_log")[0]["trade_order_no"]


def test_exchange_hold_skips_listing_open() -> None:
    with _env() as host:
        calls = _count_opens(host)
        host.futures_paper.exchange_holds = lambda symbol, side="LONG": True
        _emit(host, _event())
        _emit(host, _event())
        assert calls == []
        with host.db.session() as conn:
            state = host.db.get_runtime_state(conn, "upbit_emit:tg:2381:DIA")
        assert state and state.get("open") == "claimed"


def test_open_error_is_never_retried() -> None:
    with _env() as host:
        calls = _count_opens(host, error=sqlite3.OperationalError("database is locked"))
        _emit(host, _event())
        assert host.notify.notify_risk.call_count == 1
        _emit(host, _event())
        # 进程重启后同样不能再下单。
        restarted = ListingService(host)
        restarted.upbit_open_routed = host.listings.upbit_open_routed
        _emit(host, _event(), svc=restarted)
        assert calls == ["DIA"]
        assert len(_rows(host, "alert_log")) == 1
        assert host.send.call_count == 1


def test_retry_only_resumes_unfinished_base() -> None:
    with _env() as host:
        calls = _count_opens(host)
        real_log = host.alert_manager.log_alert

        def _flaky(conn, signal, run_id=None):
            if signal.symbol == "GENUSDT":
                raise sqlite3.OperationalError("database is locked")
            return real_log(conn, signal, run_id=run_id)

        events = [_event(base="GEN"), _event(base="DIA")]
        host.alert_manager.log_alert = _flaky
        try:
            _emit(host, *events)
            raise AssertionError("expected retryable error")
        except RuntimeError:
            pass
        assert calls == ["DIA"]
        host.alert_manager.log_alert = real_log
        _emit(host, *events)
        assert calls == ["DIA", "GEN"]
        assert len(_rows(host, "alert_log")) == 2
        assert host.send.call_count == 1


def test_no_order_when_claim_cannot_be_saved() -> None:
    with _env() as host:
        calls = _count_opens(host)
        with patch.object(host.db, "set_runtime_state", side_effect=RuntimeError("disk full")):
            try:
                _emit(host, _event())
                raise AssertionError("expected retryable error")
            except RuntimeError:
                pass
        assert calls == []
        assert _rows(host, "alert_log") == []
        _emit(host, _event())
        assert calls == ["DIA"]
        assert host.send.call_count == 1


def test_same_base_from_other_source_opens_once() -> None:
    with _env() as host:
        calls = _count_opens(host)
        _emit(host, _event(notice_id="5000"))
        _emit(host, _event(notice_id="tg:2381", shift=5))
        assert calls == ["DIA"]
        with host.db.session() as conn:
            host.db.set_runtime_state(
                conn, "upbit_open_last:DIA", {"notice_id": "5000", "at": 0}
            )
        _emit(host, _event(notice_id="6000", shift=10))
        assert calls == ["DIA", "DIA"]


def _detector(host, posts: list[dict]) -> UpbitXListingDetector:
    Path(host.config["upbit"]["x"]["seen_path"]).write_text('["tg:1"]')
    det = UpbitXListingDetector(host.config)
    det.fetch_posts = MagicMock(return_value=posts)
    return det


def _post(pid: str, base: str) -> dict:
    return {
        "id": pid,
        "text": f"코인({base}) 신규 거래지원 안내",
        "url": "",
        "source": "telegram",
        "published_at": datetime.now(timezone.utc).isoformat(),
    }


def test_failed_notice_does_not_block_batch() -> None:
    with _env() as host:
        calls = _count_opens(host)
        det = _detector(host, [_post("tg:3", "ICNT"), _post("tg:2", "MAGMA")])
        real_emit = host.listings.emit_upbit_notice

        async def _flaky(events):
            if events[0].notice_id == "tg:3":
                raise RuntimeError("boom")
            await real_emit(events)

        host.listings.emit_upbit_notice = _flaky
        try:
            asyncio.run(host.listings.process_upbit_batch(det, det.poll()))
            raise AssertionError("expected batch error")
        except RuntimeError as exc:
            assert "tg:3" in str(exc)
        assert calls == ["MAGMA"]
        assert "tg:2" in det._seen

        host.listings.emit_upbit_notice = real_emit
        retry = det.poll()
        assert [e.notice_id for e in retry] == ["tg:3"]
        asyncio.run(host.listings.process_upbit_batch(det, retry))
        assert calls == ["MAGMA", "ICNT"]
        assert det.poll() == []


def test_x_post_without_time_uses_snowflake() -> None:
    with _env() as host:
        # 来自 jina 的旧帖没有时间字段，由 id 还原后会被过期过滤。
        post = _post("x:1641009608822231041", "OLD")
        post.pop("published_at")
        (ev,) = _detector(host, [post]).poll()
        assert ev.published_at is not None and ev.published_at.year == 2023
        calls = _count_opens(host)
        _emit(host, ev)
        assert calls == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("ok")
