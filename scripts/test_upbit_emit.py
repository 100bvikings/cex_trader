"""Upbit 上币告警发出路径：配置可读、缺依赖时不能在 emit 里直接崩掉。"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.upbit_listing import UpbitListingEvent
from live.services.listing import ListingService


def _host(*, force_open: bool = False) -> MagicMock:
    host = MagicMock()
    host.config = {
        "upbit": {"telegram_alert": True, "max_force_open_age_seconds": 7200},
        "pump": {},
    }
    host.signal_sources.wants_force_open.return_value = force_open
    host.exchange_router.availability.return_value = []
    host.paper.get_balance.return_value = 1000.0
    host.state.stats = {"alerts": 0}
    host.alert_manager.log_alert.return_value = 11
    session = MagicMock()
    session.__enter__.return_value = MagicMock()
    session.__exit__.return_value = False
    host.db.session.return_value = session
    return host


def _event(*, age_seconds: float = 30) -> UpbitListingEvent:
    now = datetime.now(timezone.utc)
    return UpbitListingEvent(
        notice_id="tg:2381",
        base="DIA",
        title="[TELEGRAM] [거래] 디아(DIA) 신규 거래지원 안내",
        url="https://t.me/upbit_news/2381",
        detected_at=now,
        published_at=now - timedelta(seconds=age_seconds),
    )


def test_emit_upbit_notice_sends_alert() -> None:
    host = _host(force_open=False)
    svc = ListingService(host)
    with patch("live.services.listing.send_telegram") as send, patch(
        "live.services.listing.attach_venue_to_signal"
    ):
        asyncio.run(svc.emit_upbit_notice([_event()]))
    assert send.call_count == 1
    assert host.alert_manager.log_alert.call_count == 1
    signal = host.alert_manager.log_alert.call_args.args[1]
    assert signal.alert_type == "UPBIT_LISTING"
    assert signal.symbol == "DIAUSDT"
    assert signal.signal_source == "upbit_listing"


def test_stale_listing_alerts_without_force_open() -> None:
    host = _host(force_open=True)
    svc = ListingService(host)
    opened = {"n": 0}

    async def _count(*_a, **_k):
        opened["n"] += 1
        return False

    svc.upbit_open_routed = _count  # type: ignore[method-assign]
    with patch("live.services.listing.send_telegram"), patch(
        "live.services.listing.attach_venue_to_signal"
    ):
        asyncio.run(svc.emit_upbit_notice([_event(age_seconds=8000)]))
    assert host.alert_manager.log_alert.call_count == 1
    assert opened["n"] == 0


def test_fresh_listing_attempts_force_open() -> None:
    host = _host(force_open=True)
    svc = ListingService(host)
    opened = {"n": 0}

    async def _count(*_a, **_k):
        opened["n"] += 1
        return True

    svc.upbit_open_routed = _count  # type: ignore[method-assign]
    with patch("live.services.listing.send_telegram"), patch(
        "live.services.listing.attach_venue_to_signal"
    ):
        asyncio.run(svc.emit_upbit_notice([_event(age_seconds=20)]))
    assert opened["n"] == 1


if __name__ == "__main__":
    test_emit_upbit_notice_sends_alert()
    test_stale_listing_alerts_without_force_open()
    test_fresh_listing_attempts_force_open()
    print("ok")
