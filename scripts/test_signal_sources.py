#!/usr/bin/env python3
"""signal_sources 健康状态与告警 source 推断自测。"""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis.db import Database
from api.serializers import row_to_alert
from core.signal_sources import (
    BinanceMarketSource,
    UpbitListingSource,
    infer_signal_source,
)


def test_infer() -> None:
    assert infer_signal_source("UPBIT_LISTING") == "upbit_listing"
    assert infer_signal_source("PUMP_USDT_M") == "binance_market"
    assert infer_signal_source("SELL_STOP_LOSS") == "binance_market"


def test_binance_status() -> None:
    src = BinanceMarketSource(stale_ok_seconds=30, stale_down_seconds=60)
    st = src.status()
    assert st.status == "unknown"
    src.note_ticker()
    assert src.status().status == "ok"
    src._last_ticker_at = datetime.now(timezone.utc) - timedelta(seconds=45)
    assert src.status().status == "degraded"
    src._last_ticker_at = datetime.now(timezone.utc) - timedelta(seconds=120)
    assert src.status().status == "down"


def test_upbit_degraded_when_cms_down_social_ok() -> None:
    src = UpbitListingSource(stale_ok_seconds=90, stale_down_seconds=600)
    src.note_cms_error("Upbit HTTP 403")
    src.note_cms_error("Upbit HTTP 403")
    src.note_cms_error("Upbit HTTP 403")
    src.note_social_ok()
    st = src.status()
    assert st.status == "degraded"
    assert any(c.id == "cms" and c.status in ("down", "degraded") for c in st.channels)
    assert any(c.id == "social" and c.status == "ok" for c in st.channels)
    assert st.force_open is True
    assert st.force_open_side == "LONG"


def test_force_open_policy() -> None:
    from core.signal_sources import BinanceMarketSource, SignalSourceRegistry

    reg = SignalSourceRegistry()
    bn = BinanceMarketSource()
    up = UpbitListingSource()
    reg.register(bn)
    reg.register(up)
    assert reg.wants_force_open("binance_market") is False
    assert reg.wants_force_open("upbit_listing") is True
    assert reg.force_open_side("upbit_listing") == "LONG"
    up.set_policy(enabled=True, social_enabled=True, force_open=False)
    assert reg.wants_force_open("upbit_listing") is False
    assert up.status().force_open is False
    assert "不开仓" in (up.status().force_open_label_zh or "")


def test_signal_sources_runtime_snapshot_and_api_resolve() -> None:
    """只读 API 无 monitor_ref 时，仍能从库快照拿到信号源列表。"""
    from api.monitor_status import placeholder_signal_sources, resolve_monitor_status
    from runtime.state_store import load_signal_sources, save_signal_sources

    ph = placeholder_signal_sources()
    assert len(ph) == 2
    assert {x["id"] for x in ph} == {"binance_market", "upbit_listing"}

    with tempfile.TemporaryDirectory() as td:
        db = Database(str(Path(td) / "t.db"))
        items = [
            {
                "id": "binance_market",
                "name": "binance_market",
                "name_zh": "币安K线行情",
                "short_zh": "币安行情",
                "status": "ok",
                "detail": "行情正常",
                "force_open": False,
                "force_open_label_zh": "条件开仓",
            },
            {
                "id": "upbit_listing",
                "name": "upbit_listing",
                "name_zh": "Upbit上币公告",
                "short_zh": "Upbit上币",
                "status": "degraded",
                "detail": "CMS 403",
                "force_open": True,
                "force_open_side": "LONG",
                "force_open_label_zh": "强制开LONG",
            },
        ]
        with db.session() as conn:
            save_signal_sources(db, conn, items)
            loaded = load_signal_sources(db, conn)
        assert loaded and loaded[0]["status"] == "ok"

        # 模拟只读 API：无 monitor_ref、健康口不可达 → 读库
        status = resolve_monitor_status(
            db,
            {"runtime": {"monitor_health_url": "http://127.0.0.1:1/health"}},
            monitor_ref=None,
        )
        assert status["signal_sources"][0]["id"] == "binance_market"
        assert status["signal_sources"][0]["status"] == "ok"
        assert status["signal_sources"][1]["status"] == "degraded"


def test_alert_source_persist_and_infer() -> None:
    with tempfile.TemporaryDirectory() as td:
        db = Database(str(Path(td) / "t.db"))
        with db.session() as conn:
            db.insert_alert(
                conn,
                {
                    "symbol": "AAAUSDT",
                    "market": "usdt_m",
                    "alert_type": "PUMP_USDT_M",
                    "alert_level": "A",
                    "score": 80,
                    "price": 1.0,
                    "signal_time": datetime.now(timezone.utc).isoformat(),
                    "message": "t",
                    "score_breakdown": {},
                    "signal_source": "binance_market",
                },
            )
            db.insert_alert(
                conn,
                {
                    "symbol": "BBBUSDT",
                    "market": "usdt_m",
                    "alert_type": "UPBIT_LISTING",
                    "alert_level": "S",
                    "score": 100,
                    "price": 0,
                    "signal_time": datetime.now(timezone.utc).isoformat(),
                    "message": "upbit",
                    "score_breakdown": {},
                    # 省略 signal_source → 由 alert_type 推断
                },
            )
            rows = db.get_recent_alerts(conn, limit=10)
            by_sym = {r["symbol"]: row_to_alert(r) for r in rows}
            assert by_sym["AAAUSDT"]["signal_source"] == "binance_market"
            assert by_sym["BBBUSDT"]["signal_source"] == "upbit_listing"
            assert "上币" in by_sym["BBBUSDT"]["signal_source_label"] or "Upbit" in by_sym[
                "BBBUSDT"
            ]["signal_source_label"]


def main() -> None:
    test_infer()
    test_binance_status()
    test_upbit_degraded_when_cms_down_social_ok()
    test_force_open_policy()
    test_signal_sources_runtime_snapshot_and_api_resolve()
    test_alert_source_persist_and_infer()
    print("test_signal_sources: OK")


if __name__ == "__main__":
    main()
