"""Upbit 官方社媒（X / Telegram）上币帖解析。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.upbit_x import UpbitXListingDetector


def test_is_listing_and_exclude_postpone() -> None:
    det = UpbitXListingDetector({"upbit": {"require_krw_market": True, "x": {"enabled": True}}})
    assert det._is_listing_post(
        "신규 디지털 자산 밈코인(MEME2) 거래지원 안내\n✅ 지원 마켓: KRW, USDT 마켓"
    )
    assert det._is_listing_post("Market Support Memecoin(MEME2)\nSupported Markets: KRW, USDT")
    assert det._is_listing_post("[거래] 밈코인(MEME2) 신규 거래지원 안내 (KRW, USDT 마켓)")
    # IOTX 类：…디지털 자산 추가（非「거래지원 안내」）
    assert det._is_listing_post(
        "[거래] 아이오텍스(IOTX) KRW, USDT 마켓 디지털 자산 추가 🔗 공지사항 확인하기"
    )
    assert det._extract_bases(
        "[거래] 아이오텍스(IOTX) KRW, USDT 마켓 디지털 자산 추가"
    ) == ["IOTX"]
    assert not det._is_listing_post(
        "신규 디지털 자산 리추얼(RITUAL) 거래지원 개시 시점 연기 안내\n지원 마켓: KRW"
    )
    assert not det._is_listing_post(
        "[거래] 리추얼(RITUAL) 신규 거래지원 안내 (RITUAL 거래지원 개시 시점 변경 안내)"
    )


def test_extract_bases_from_text_and_hashtag() -> None:
    det = UpbitXListingDetector({"upbit": {"x": {"enabled": True}}})
    assert det._extract_bases("밈코인(MEME2) 거래지원 안내") == ["MEME2"]
    assert det._extract_bases("Market Support Ritual(RITUAL), Space and Time(SXT)") == [
        "RITUAL",
        "SXT",
    ]
    assert "MEME2" in det._extract_bases("#Upbit #MEME2 listing")


def test_btc_usdt_listing_accepted_by_default() -> None:
    """默认不过滤 KRW：BTC/USDT 上币也提取 ticker 并 emit。"""
    with tempfile.TemporaryDirectory() as td:
        seen = Path(td) / "seen_x.json"
        det = UpbitXListingDetector(
            {
                "upbit": {
                    "enabled": True,
                    "require_krw_market": False,
                    "x": {"enabled": True, "seen_path": str(seen)},
                }
            }
        )
        det._bootstrapped = True
        det.fetch_posts = MagicMock(  # type: ignore[method-assign]
            return_value=[
                {
                    "id": "tg:2301",
                    "text": "[거래] 베로나(VERONA), 조(JOE) 신규 거래지원 안내 (BTC, USDT 마켓)",
                    "url": "https://t.me/upbit_news/2301",
                    "source": "telegram",
                }
            ]
        )
        events = det.poll()
        bases = sorted({e.base for e in events})
        assert bases == ["JOE", "VERONA"]


def test_bootstrap_then_emit_new_post() -> None:
    with tempfile.TemporaryDirectory() as td:
        seen = Path(td) / "seen_x.json"
        det = UpbitXListingDetector(
            {
                "upbit": {
                    "enabled": True,
                    "require_krw_market": True,
                    "x": {"enabled": True, "seen_path": str(seen)},
                }
            }
        )
        det.fetch_posts = MagicMock(  # type: ignore[method-assign]
            return_value=[
                {
                    "id": "tg:100",
                    "text": "신규 디지털 자산 푸(FOO) 거래지원 안내 지원 마켓: KRW",
                    "url": "https://t.me/upbit_news/100",
                    "source": "telegram",
                }
            ]
        )
        assert det.poll() == []
        assert "tg:100" in det._seen

        det.fetch_posts = MagicMock(  # type: ignore[method-assign]
            return_value=[
                {
                    "id": "tg:100",
                    "text": "old",
                    "url": "https://t.me/upbit_news/100",
                    "source": "telegram",
                },
                {
                    "id": "tg:200",
                    "text": "[거래] 바(BAR) 신규 거래지원 안내 (KRW, USDT 마켓)",
                    "url": "https://t.me/upbit_news/200",
                    "source": "telegram",
                },
            ]
        )
        events = det.poll()
        assert len(events) == 1
        assert events[0].base == "BAR"
        assert events[0].notice_id == "tg:200"
        assert "[TELEGRAM]" in events[0].title


def test_telegram_parser_keeps_id_with_own_text() -> None:
    page = """
    <div class="tgme_widget_message" data-post="upbit_news/2380">
      <div class="tgme_widget_message_text js-message_text">[이벤트] [RLUSD FLOW] 거래 미션</div>
      <a class="tgme_widget_message_date" href="https://t.me/upbit_news/2380">
        <time datetime="2026-12-23T06:49:40+00:00" class="time">06:49</time>
      </a>
    </div>
    <div class="tgme_widget_message" data-post="upbit_news/2381">
      <div class="tgme_widget_message_text js-message_text">[거래] 디아(DIA), 젠레이어(GEN), 네오소울(DNA) 신규 거래지원 안내 확인&#33;</div>
      <a class="tgme_widget_message_date" href="https://t.me/upbit_news/2381">
        <time datetime="2026-12-23T06:50:01+00:00" class="time">06:50</time>
      </a>
    </div>
    """
    from core.upbit_x import parse_telegram_html

    posts = parse_telegram_html(page, "upbit_news")
    assert [p["id"] for p in posts] == ["tg:2381", "tg:2380"]
    assert "DIA" in posts[0]["text"]
    assert "GEN" in posts[0]["text"]
    assert "DNA" in posts[0]["text"]
    assert posts[0]["text"].endswith("확인!")
    assert posts[0]["published_at"] == "2026-12-23T06:50:01+00:00"
    assert "RLUSD" in posts[1]["text"]
    assert "DIA" not in posts[1]["text"]

    det = UpbitXListingDetector({"upbit": {"enabled": True, "x": {"enabled": True}}})
    assert det._is_listing_post(posts[0]["text"])
    assert det._extract_bases(posts[0]["text"]) == ["DIA", "GEN", "DNA"]
    assert not det._is_listing_post(
        "[거래] 디아(DIA), 젠레이어(GEN), 네오소울(DNA) 신규 거래지원 안내 (GEN 거래지원 개시 시점 변경 안내)"
    )


def test_listing_stays_pending_until_emit_ack() -> None:
    with tempfile.TemporaryDirectory() as td:
        seen = Path(td) / "seen_x.json"
        seen.write_text('["tg:1"]')
        det = UpbitXListingDetector(
            {
                "upbit": {
                    "enabled": True,
                    "x": {"enabled": True, "seen_path": str(seen)},
                }
            }
        )
        det.fetch_posts = MagicMock(  # type: ignore[method-assign]
            return_value=[
                {
                    "id": "tg:2381",
                    "text": "[거래] 디아(DIA), 젠레이어(GEN), 네오소울(DNA) 신규 거래지원 안내",
                    "url": "https://t.me/upbit_news/2381",
                    "source": "telegram",
                    "published_at": "2026-12-23T06:50:01+00:00",
                }
            ]
        )
        events = det.poll()
        assert sorted({e.base for e in events}) == ["DIA", "DNA", "GEN"]
        assert events[0].published_at is not None
        assert "tg:2381" not in det._seen
        assert det.poll() == []
        det.release_pending(["tg:2381"])
        again = det.poll()
        assert len(again) == 3
        det.mark_emitted(["tg:2381"])
        assert "tg:2381" in det._seen
        assert det.poll() == []


def test_telegram_live_smoke() -> None:
    det = UpbitXListingDetector(
        {
            "upbit": {
                "enabled": True,
                "x": {
                    "enabled": True,
                    "telegram_fallback": True,
                    "seen_path": "/tmp/seen_upbit_social_smoke.json",
                },
            }
        }
    )
    posts = det._fetch_via_telegram()
    assert len(posts) >= 1
    assert any("거래지원" in (p.get("text") or "") or "MEME2" in (p.get("text") or "") for p in posts)


if __name__ == "__main__":
    test_is_listing_and_exclude_postpone()
    test_extract_bases_from_text_and_hashtag()
    test_btc_usdt_listing_accepted_by_default()
    test_bootstrap_then_emit_new_post()
    test_telegram_parser_keeps_id_with_own_text()
    test_listing_stays_pending_until_emit_ack()
    if __import__("os").environ.get("UPBIT_LIVE_SMOKE") == "1":
        test_telegram_live_smoke()
    from core.upbit_listing import UpbitListingDetector

    det = UpbitListingDetector({"upbit": {"require_krw_market": True}})
    assert det._is_listing_title("Market Support Memecoin(MEME2) (KRW Market)")
    assert not det._is_listing_title("신규 디지털 자산 리추얼(RITUAL) 거래지원 개시 시점 연기 안내")
    print("ok")
