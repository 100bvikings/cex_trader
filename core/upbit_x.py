"""Upbit 官方社媒上币监控（X + Telegram）。

VPS 上 api-manager.upbit.com 常被 Cloudflare 硬拦。优先顺序：
1. X API（配置了 Bearer）
2. 官方 Telegram 公开页 https://t.me/s/upbit_news（无需密钥，VPS 可用）
3. jina 读 @Official_Upbit 公开时间线（可能限流）
"""

from __future__ import annotations

import html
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
# 每条消息自己的 data-post 才是 id。日期链接在正文之后，旧正则会把下一条正文配到上一条 id。
_TG_POST = re.compile(
    r'data-post="(?P<chan>[A-Za-z0-9_]+)/(?P<mid>\d+)"(?P<body>.*?)(?=data-post="|\Z)',
    re.S,
)
_TG_TEXT = re.compile(
    r'class="tgme_widget_message_text[^"]*"[^>]*>(?P<body>.*?)</div>',
    re.S,
)
_TG_TIME = re.compile(r'datetime="(?P<dt>[^"]+)"')
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def _strip_html(raw: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _parse_telegram_time(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _x_snowflake_time(notice_id: str) -> datetime | None:
    """从 X 帖子 id（snowflake）还原发布时间，jina 回退源没有时间字段。"""
    if not notice_id.startswith("x:"):
        return None
    tid = notice_id[2:]
    if not tid.isdigit() or len(tid) < 18:
        return None
    ms = (int(tid) >> 22) + 1288834974657
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def parse_telegram_html(page: str, channel: str) -> list[dict[str, str]]:
    """从 t.me/s 页面解析消息，新→旧。id 与正文必须来自同一条 data-post。"""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    want = (channel or "").lstrip("@")
    for m in _TG_POST.finditer(page or ""):
        chan = m.group("chan")
        mid = m.group("mid")
        if want and chan != want:
            continue
        if mid in seen:
            continue
        body = m.group("body") or ""
        text_m = _TG_TEXT.search(body)
        if not text_m:
            continue
        text = _strip_html(text_m.group("body"))
        if not text:
            continue
        seen.add(mid)
        time_m = _TG_TIME.search(body)
        item = {
            "id": f"tg:{mid}",
            "text": text,
            "url": f"https://t.me/{chan}/{mid}",
            "source": "telegram",
        }
        if time_m:
            item["published_at"] = time_m.group("dt")
        out.append(item)
    out.reverse()
    return out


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
        if not hasattr(self, "_pending"):
            self._pending: set[str] = set()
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
                    "published_at": str(row.get("created_at") or ""),
                }
            )
        return out

    def _fetch_via_telegram(self) -> list[dict[str, str]]:
        url = f"https://t.me/s/{self.telegram_channel}"
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            resp = client.get(url, headers={"User-Agent": _BROWSER_UA, "Accept": "text/html"})
            resp.raise_for_status()
            html = resp.text
        out = parse_telegram_html(html, self.telegram_channel)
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
            if not pid or pid in self._seen or pid in self._pending:
                continue
            text = str(p.get("text") or "")
            if not self._is_listing_post(text):
                self._seen.add(pid)
                dirty = True
                continue
            if not self._require_krw(text):
                logger.info("Upbit social %s listing but no KRW — skip: %s", pid, text[:80])
                self._seen.add(pid)
                dirty = True
                continue
            bases = self._extract_bases(text)
            if not bases:
                logger.info("Upbit social %s matched but no ticker: %s", pid, text[:100])
                self._seen.add(pid)
                dirty = True
                continue
            # 上币帖先挂起，emit 成功后再写入 seen，失败则下一轮重试。
            self._pending.add(pid)
            url = str(p.get("url") or "")
            src = str(p.get("source") or "x").upper()
            title = text.split("\n")[0].strip() or text[:120]
            published = _parse_telegram_time(
                str(p.get("published_at") or "")
            ) or _x_snowflake_time(pid)
            logger.info("Upbit social listing %s bases=%s: %s", pid, ",".join(bases), title[:80])
            for base in bases:
                events.append(
                    UpbitListingEvent(
                        notice_id=pid,
                        base=base,
                        title=f"[{src}] {title}",
                        url=url,
                        detected_at=now,
                        raw={"id": pid, "text": text, "source": p.get("source")},
                        published_at=published,
                    )
                )
        if dirty:
            self._save_seen()
        return events

    def mark_emitted(self, notice_ids: list[str]) -> None:
        for nid in notice_ids:
            key = str(nid or "")
            if not key:
                continue
            self._pending.discard(key)
            self._seen.add(key)
        self._save_seen()

    def release_pending(self, notice_ids: list[str]) -> None:
        for nid in notice_ids:
            self._pending.discard(str(nid or ""))
