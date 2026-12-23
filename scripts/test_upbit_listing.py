"""Upbit 上币公告解析 + 强制开仓门槛豁免。"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import AlertLevel, PumpMetrics, ScoreBreakdown
from core.upbit_listing import UpbitListingDetector, format_upbit_telegram
from trading.models import TradeSignal
from trading.paper import PaperTradingExecutor


def test_extract_bases_en_and_ko() -> None:
    assert UpbitListingDetector.extract_bases(
        "Market Support for Haedal Protocol(HAEDAL) (KRW Market)"
    ) == ["HAEDAL"]
    assert UpbitListingDetector.extract_bases(
        "밈코인(MEME2) 신규 거래지원 안내 (KRW, USDT 마켓)"
    ) == ["MEME2"]
    bases = UpbitListingDetector.extract_bases(
        "Market Support for Ritual(RITUAL), Space and Time(SXT), Tellor(TRB) (KRW Market)"
    )
    assert bases == ["RITUAL", "SXT", "TRB"]


def test_listing_title_filter() -> None:
    # 默认：只盯 ticker，不要求 Upbit 报价币种是 KRW
    det_default = UpbitListingDetector({"upbit": {}})
    assert det_default.require_krw is False
    assert det_default._is_listing_title(
        "Market Support for Verona(VERONA), Joe(JOE) (BTC, USDT Market)"
    )
    assert det_default._is_listing_title(
        "[거래] 아이오텍스(IOTX) KRW, USDT 마켓 디지털 자산 추가"
    )
    assert UpbitListingDetector.extract_bases(
        "Market Support for Verona(VERONA), Joe(JOE) (BTC, USDT Market)"
    ) == ["VERONA", "JOE"]

    det = UpbitListingDetector({"upbit": {"require_krw_market": True}})
    assert det._is_listing_title(
        "Market Support for Haedal Protocol(HAEDAL) (KRW Market)"
    )
    assert not det._is_listing_title("Investment Warning (REI)")
    assert not det._is_listing_title(
        "Market Support for KGeN(KGEN) (BTC, USDT Market)"
    )  # no KRW when require_krw
    det_any = UpbitListingDetector({"upbit": {"require_krw_market": False}})
    assert det_any._is_listing_title(
        "Market Support for KGeN(KGEN) (BTC, USDT Market)"
    )


def test_bootstrap_marks_seen_without_events() -> None:
    with tempfile.TemporaryDirectory() as td:
        seen = Path(td) / "seen.json"
        det = UpbitListingDetector(
            {"upbit": {"enabled": True, "seen_path": str(seen), "require_krw_market": True}}
        )
        notices = [
            {
                "id": 1001,
                "title": "Market Support for Foo(FOO) (KRW Market)",
                "uuid": "u1",
            }
        ]
        det.fetch_notices = MagicMock(return_value=notices)  # type: ignore[method-assign]
        assert det.poll() == []
        assert "1001" in det._seen
        # second poll with same id → still empty
        assert det.poll() == []


def test_poll_emits_new_listing() -> None:
    with tempfile.TemporaryDirectory() as td:
        seen = Path(td) / "seen.json"
        seen.write_text(json.dumps(["1"]))
        det = UpbitListingDetector(
            {"upbit": {"enabled": True, "seen_path": str(seen), "require_krw_market": True}}
        )
        det.fetch_notices = MagicMock(  # type: ignore[method-assign]
            return_value=[
                {
                    "id": 2002,
                    "title": "Market Support for Bar(BAR) (KRW Market)",
                    "uuid": "u2",
                }
            ]
        )
        events = det.poll()
        assert len(events) == 1
        assert events[0].base == "BAR"
        assert events[0].notice_id == "2002"


def test_force_open_skips_score_gates() -> None:
    db = MagicMock()
    cfg = {
        "trading": {
            "enabled": True,
            "buy_triggers": {
                "alert_levels": ["A"],
                "alert_types": ["PUMP_SPOT"],
                "min_score": 72,
                "force_open_alert_types": ["UPBIT_LISTING"],
                "min_cost_usdt": 5,
            },
            "paper": {
                "initial_balance_usdt": 10000,
                "fixed_usdt": 500,
                "max_open_positions": 5,
                "max_position_per_symbol": 1,
            },
        }
    }
    ex = PaperTradingExecutor(cfg, db, run_id="live")
    ex._positions = {}
    ex.get_balance = lambda: 10000.0  # type: ignore[method-assign]
    signal = TradeSignal(
        symbol="BARUSDT",
        market="spot",
        side="buy",
        price=1.0,
        alert_type="UPBIT_LISTING",
        alert_level=AlertLevel.S,
        score=ScoreBreakdown(total=0),
        signal_time=datetime.now(timezone.utc),
        metrics=PumpMetrics(change_1h_pct=0.0),
    )
    assert ex._buy_skip_reason(signal) is None

    # normal pump with score 0 still blocked
    pump = TradeSignal(
        symbol="BARUSDT",
        market="spot",
        side="buy",
        price=1.0,
        alert_type="PUMP_SPOT",
        alert_level=AlertLevel.A,
        score=ScoreBreakdown(total=10),
        signal_time=datetime.now(timezone.utc),
        metrics=PumpMetrics(change_1h_pct=10.0),
    )
    reason = ex._buy_skip_reason(pump)
    assert reason is not None


def test_telegram_format_marks_upbit_and_no_pair() -> None:
    text = format_upbit_telegram(
        title="Market Support for Foo(FOO) (KRW Market)",
        url="https://upbit.com/x",
        rows=[("FOOUSDT", False, False), ("BARUSDT", True, True)],
    )
    assert "🇰🇷 [UPBIT]" in text
    assert "币安无交易对" in text
    assert "将尝试开仓" in text
    assert "FOOUSDT" in text


def test_fetch_notices_sends_browser_ua_and_retries_403() -> None:
    from unittest.mock import patch

    import httpx

    det = UpbitListingDetector({"upbit": {"enabled": True, "fetch_retries": 2}})
    calls: list[dict] = []

    class FakeResp:
        def __init__(self, code: int, payload: dict | None = None):
            self.status_code = code
            self._payload = payload or {"data": {"notices": []}}
            self.request = MagicMock()

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "err", request=self.request, response=self
                )

        def json(self) -> dict:
            return self._payload

    def fake_get(url, params=None, headers=None):
        calls.append({"params": params, "headers": headers})
        if len(calls) == 1:
            return FakeResp(403)
        return FakeResp(
            200,
            {
                "data": {
                    "notices": [
                        {"id": 9, "title": "Market Support for Z(ZZZ) (KRW Market)", "uuid": "u"}
                    ]
                }
            },
        )

    client = MagicMock()
    client.get.side_effect = fake_get
    # 强制走 httpx 路径：curl_cffi 先失败，再回退 httpx
    with patch.object(
        UpbitListingDetector,
        "_fetch_via_curl_cffi",
        side_effect=RuntimeError("cffi disabled in test"),
    ), patch("core.upbit_listing.time.sleep"):
        notices = det.fetch_notices(client=client)
    assert len(calls) >= 1
    assert "Mozilla" in (calls[0]["headers"] or {}).get("User-Agent", "")
    assert "Origin" not in (calls[0]["headers"] or {})
    assert len(notices) == 1


if __name__ == "__main__":
    test_extract_bases_en_and_ko()
    test_listing_title_filter()
    test_bootstrap_marks_seen_without_events()
    test_poll_emits_new_listing()
    test_force_open_skips_score_gates()
    test_telegram_format_marks_upbit_and_no_pair()
    test_fetch_notices_sends_browser_ua_and_retries_403()
    print("ok")
