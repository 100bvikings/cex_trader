"""Upbit 官方社媒（X / Telegram）上币帖解析。"""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import MagicMock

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
    test_bootstrap_then_emit_new_post()
    test_telegram_live_smoke()
    from core.upbit_listing import UpbitListingDetector

    det = UpbitListingDetector({"upbit": {"require_krw_market": True}})
    assert det._is_listing_title("Market Support Memecoin(MEME2) (KRW Market)")
    assert not det._is_listing_title("신규 디지털 자산 리추얼(RITUAL) 거래지원 개시 시점 연기 안내")
    print("ok")
