"""Upbit 官方社媒上币监控（X + Telegram）。

VPS 上 api-manager.upbit.com 常被 Cloudflare 硬拦。优先顺序：
1. X API（配置了 Bearer）
2. 官方 Telegram 公开页 https://t.me/s/upbit_news（无需密钥，VPS 可用）
3. jina 读 @Official_Upbit 公开时间线（可能限流）
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from core.upbit_listing import UpbitListingDetector, UpbitListingEvent

logger = logging.getLogger(__name__)

_STATUS_URL = re.compile(
    r"https://(?:x|twitter)\.com/Official_Upbit/status/(\d+)\)?\s*([^\n\[]{8,400})",
    re.I,
)
_HASHTAG_TICKER = re.compile(r"#([A-Za-z][A-Za-z0-9]{1,14})\b")
_TG_MSG = re.compile(
    r'href="https://t\.me/(?P<chan>[A-Za-z0-9_]+)/(?P<mid>\d+)"[^>]*>.*?'
    r'class="tgme_widget_message_text[^"]*"[^>]*>(?P<body>.*?)</div>',
    re.S,
)
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def _strip_html(html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html or "", flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class UpbitXListingDetector:
    """轮询官方 X / Telegram；新上币 → UpbitListingEvent。"""

    USERNAME = "Official_Upbit"
    USER_ID = "1641009608822231041"
    JINA_URL = "https://r.jina.ai/http://x.com/Official_Upbit"
    X_API_USER_TWEETS = "https://api.x.com/2/users/{user_id}/tweets"
    TG_CHANNEL = "upbit_news"

    def __init__(self, config: dict[str, Any]) -> None:
        self.reload(config)

    def reload(self, config: dict[str, Any]) -> None:
        root = (config.get("upbit") or {}) if config else {}
        self.cfg = (root.get("x") or {}) if isinstance(root.get("x"), dict) else {}
        self.enabled = bool(self.cfg.get("enabled", True)) and bool(root.get("enabled", True))
        self.username = str(self.cfg.get("username") or self.USERNAME).lstrip("@")
        self.user_id = str(self.cfg.get("user_id") or self.USER_ID)
        self.jina_fallback = bool(self.cfg.get("jina_fallback", True))
        self.telegram_fallback = bool(self.cfg.get("telegram_fallback", True))
        self.telegram_channel = str(self.cfg.get("telegram_channel") or self.TG_CHANNEL)
        self.jina_url = str(self.cfg.get("jina_url") or self.JINA_URL)
        self.max_results = int(self.cfg.get("max_results", 20))
        self.bearer = (
            str(self.cfg.get("bearer_token") or "").strip()
            or os.environ.get("X_BEARER_TOKEN", "").strip()
            or os.environ.get("TWITTER_BEARER_TOKEN", "").strip()
            or None
        )
        seen = self.cfg.get("seen_path") or "data/seen_upbit_x_posts.json"
        self.seen_path = Path(seen)
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        self._seen: set[str] = self._load_seen()
        self._bootstrapped = bool(self._seen)
        self._filter = UpbitListingDetector({"upbit": root})

    def _load_seen(self) -> set[str]:
        if self.seen_path.exists():
            try:
                return set(json.loads(self.seen_path.read_text()))
            except Exception:
                return set()
        return set()

    def _save_seen(self) -> None:
        self.seen_path.write_text(json.dumps(sorted(self._seen), indent=2))

    @staticmethod
    def _post_url(tweet_id: str) -> str:
        return f"https://x.com/Official_Upbit/status/{tweet_id}"

    def _tg_url(self, msg_id: str) -> str:
        return f"https://t.me/{self.telegram_channel}/{msg_id}"

    def _is_listing_post(self, text: str) -> bool:
        t = text or ""
        for bad in (
            "연기",
            "Postponement",
            "Investment Warning",
            "유의 종목",
            "유의 촉구",
            "변경 안내",
            "시점 변경",
            "시점 추가 변경",
        ):
            if bad in t:
                return False
        if "Market Support" in t:
            return True
        if "거래지원 안내" in t or ("신규" in t and "거래지원" in t):
            return True
        if "신규 디지털 자산" in t and "거래지원" in t:
            return True
        # Upbit 偶发文案：…(IOTX) KRW, USDT 마켓 디지털 자산 추가
        if "디지털 자산 추가" in t or "디지털자산 추가" in t:
            return True
        return self._filter._is_listing_title(t.split("\n")[0])

    def _extract_bases(self, text: str) -> list[str]:
        bases = UpbitListingDetector.extract_bases(text)
        if bases:
            return bases
        found: list[str] = []
        for m in _HASHTAG_TICKER.finditer(text or ""):
            tag = m.group(1).upper()
            if tag in ("UPBIT", "KRW", "BTC", "USDT", "USD", "ETH"):
                continue
            if tag not in found:
                found.append(tag)
        return found

    def _require_krw(self, text: str) -> bool:
        # 与 CMS 一致：默认不要求 KRW；只在配置显式 require_krw_market=true 时过滤
        if not getattr(self._filter, "require_krw", False):
            return True
        t = (text or "").upper()
        return "KRW" in t or "원화" in (text or "")

    def fetch_posts(self) -> list[dict[str, str]]:
        """返回 [{id, text, url, source}, ...]，新→旧。"""
        errors: list[str] = []
        if self.bearer:
            try:
                posts = self._fetch_via_x_api()
                if posts:
                    return posts
            except Exception as exc:
                errors.append(f"x_api:{exc}")
                logger.warning("Upbit X API fetch failed: %s", exc)

        if self.telegram_fallback:
            try:
                posts = self._fetch_via_telegram()
                if posts:
                    return posts
            except Exception as exc:
                errors.append(f"telegram:{exc}")
                logger.warning("Upbit Telegram fetch failed: %s", exc)

        if self.jina_fallback:
            try:
                posts = self._fetch_via_jina()
                if posts:
                    return posts
            except Exception as exc:
                errors.append(f"jina:{exc}")
                logger.warning("Upbit X jina fetch failed: %s", exc)

        if errors:
            raise RuntimeError("; ".join(errors))
        return []

    def _fetch_via_x_api(self) -> list[dict[str, str]]:
        params = {
            "max_results": max(5, min(self.max_results, 100)),
            "exclude": "retweets,replies",
            "tweet.fields": "created_at,text,lang",
        }
        headers = {"Authorization": f"Bearer {self.bearer}"}
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            resp = client.get(
                self.X_API_USER_TWEETS.format(user_id=self.user_id),
                params=params,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json().get("data") or []
        out: list[dict[str, str]] = []
        for row in data:
            tid = str(row.get("id") or "")
            text = str(row.get("text") or "")
            if not tid or not text:
                continue
            out.append(
                {
                    "id": f"x:{tid}",
                    "text": text,
                    "url": self._post_url(tid),
                    "source": "x",
                }
            )
        return out

    def _fetch_via_telegram(self) -> list[dict[str, str]]:
        url = f"https://t.me/s/{self.telegram_channel}"
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            resp = client.get(url, headers={"User-Agent": _BROWSER_UA, "Accept": "text/html"})
            resp.raise_for_status()
            html = resp.text
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for m in _TG_MSG.finditer(html):
            mid = m.group("mid")
            if mid in seen:
                continue
            seen.add(mid)
            text = _strip_html(m.group("body"))
            if not text:
                continue
            out.append(
                {
                    "id": f"tg:{mid}",
                    "text": text,
                    "url": self._tg_url(mid),
                    "source": "telegram",
                }
            )
        # 页面顺序旧→新时反转；t.me/s 一般新在下，保持原序也可
        out.reverse()
        return out[: max(self.max_results, 5)]

    def _fetch_via_jina(self) -> list[dict[str, str]]:
        headers = {
            "User-Agent": _BROWSER_UA,
            "Accept": "text/plain",
            "X-Return-Format": "markdown",
        }
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            resp = client.get(self.jina_url, headers=headers)
            resp.raise_for_status()
            body = resp.text
        out: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for m in _STATUS_URL.finditer(body):
            tid = m.group(1)
            if tid in seen_ids:
                continue
            seen_ids.add(tid)
            text = m.group(2).strip()
            out.append(
                {
                    "id": f"x:{tid}",
                    "text": text,
                    "url": self._post_url(tid),
                    "source": "jina",
                }
            )
        return out

    def poll(self) -> list[UpbitListingEvent]:
        if not self.enabled:
            return []
        try:
            posts = self.fetch_posts()
        except Exception as exc:
            logger.warning("Upbit social fetch failed: %s", exc)
            return []

        now = datetime.now(timezone.utc)
        if not self._bootstrapped:
            for p in posts:
                pid = p.get("id") or ""
                if pid:
                    self._seen.add(pid)
            self._bootstrapped = True
            self._save_seen()
            logger.info(
                "Upbit social detector bootstrapped with %d seen posts",
                len(self._seen),
            )
            return []

        events: list[UpbitListingEvent] = []
        dirty = False
        for p in posts:
            pid = str(p.get("id") or "")
            if not pid or pid in self._seen:
                continue
            self._seen.add(pid)
            dirty = True
            text = str(p.get("text") or "")
            if not self._is_listing_post(text):
                continue
            if not self._require_krw(text):
                logger.info("Upbit social %s listing but no KRW — skip: %s", pid, text[:80])
                continue
            bases = self._extract_bases(text)
            if not bases:
                logger.info("Upbit social %s matched but no ticker: %s", pid, text[:100])
                continue
            url = str(p.get("url") or "")
            src = str(p.get("source") or "x").upper()
            title = text.split("\n")[0].strip() or text[:120]
            for base in bases:
                events.append(
                    UpbitListingEvent(
                        notice_id=pid,
                        base=base,
                        title=f"[{src}] {title}",
                        url=url,
                        detected_at=now,
                        raw={"id": pid, "text": text, "source": p.get("source")},
                    )
                )
        if dirty:
            self._save_seen()
        return events
