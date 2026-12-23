"""Upbit 上币公告监控 → 提取 ticker，供币安强制开仓。"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# EN: Market Support for Foo(BAR) (KRW Market)
# KO: 밈코인(MEME2) 신규 거래지원 안내 (KRW, USDT 마켓)
_TICKER_IN_PARENS = re.compile(r"\(([A-Za-z0-9]{2,15})\)")
_DEFAULT_INCLUDE = (
    "Market Support for",
    "Market Support",  # X 帖常用：Market Support Memecoin(MEME2)
    "신규 거래지원",
    "신규 디지털 자산",
    "거래지원 안내",
    # 例：아이오텍스(IOTX) KRW, USDT 마켓 디지털 자산 추가
    "디지털 자산 추가",
    "디지털자산 추가",
)
_DEFAULT_EXCLUDE = (
    "Investment Warning",
    "유의 촉구",
    "유의 종목",
    "거래지원 종료",
    "Termination of",
    "Delisting",
    "연기",  # 交易支持延期
    "Postponement",
)

# 浏览器头；不要带 Origin（Upbit 对 Origin 有更严限频）
_BROWSER_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://upbit.com/service_center/notice",
}


@dataclass
class UpbitListingEvent:
    notice_id: str
    base: str
    title: str
    url: str
    detected_at: datetime
    raw: dict[str, Any] | None = None
    published_at: datetime | None = None


def format_upbit_telegram(
    *,
    title: str,
    url: str,
    rows: list[tuple[str, bool, bool]],
    venue_lines: list[str] | None = None,
) -> str:
    """特殊标记的 Upbit 来源告警文案（每条公告只发一次）。"""
    lines = [
        "🇰🇷 [UPBIT] 上币公告",
        title,
    ]
    for symbol, on_spot, on_fut in rows:
        if on_spot or on_fut:
            action = "将尝试开仓"
        else:
            action = "币安无交易对"
        lines.append(
            f"• {symbol}  binance spot={'Y' if on_spot else 'N'}  "
            f"fut={'Y' if on_fut else 'N'}  ({action})"
        )
    if venue_lines:
        lines.append("多所可用性:")
        lines.extend(venue_lines)
    if url:
        lines.append(url)
    return "\n".join(lines)


def _notice_published_at(notice: dict[str, Any]) -> datetime | None:
    for key in ("listed_at", "created_at", "updated_at", "published_at"):
        raw = notice.get(key)
        if not raw:
            continue
        text = str(raw).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return None


def _parse_notices_payload(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    notices = data.get("notices") or data.get("list") or []
    return list(notices)


class UpbitListingDetector:
    """轮询 Upbit 公告；仅对新 notice 提取上币 ticker。"""

    API_URL = "https://api-manager.upbit.com/api/v1/announcements"

    def __init__(self, config: dict[str, Any]) -> None:
        self.reload(config)

    def reload(self, config: dict[str, Any]) -> None:
        self.cfg = (config.get("upbit") or {}) if config else {}
        self.enabled = bool(self.cfg.get("enabled", True))
        self.category = str(self.cfg.get("category", "trade"))
        self.per_page = int(self.cfg.get("per_page", 20))
        # 默认不过滤 Upbit 报价币种（KRW/BTC/USDT）；只取上币 ticker，再去各所择优开仓
        self.require_krw = bool(self.cfg.get("require_krw_market", False))
        self.title_include = list(self.cfg.get("title_include") or _DEFAULT_INCLUDE)
        self.title_exclude = list(self.cfg.get("title_exclude") or _DEFAULT_EXCLUDE)
        self.fetch_retries = int(self.cfg.get("fetch_retries", 2))
        self.impersonate = str(self.cfg.get("impersonate") or "chrome120")
        # 机房 IP 常被 CF 硬拦；可配 HTTP(S) 代理（优先 upbit.proxy）
        self.proxy = (
            str(self.cfg.get("proxy") or "").strip()
            or os.environ.get("UPBIT_HTTPS_PROXY", "").strip()
            or os.environ.get("HTTPS_PROXY", "").strip()
            or os.environ.get("https_proxy", "").strip()
            or None
        )
        seen = self.cfg.get("seen_path") or "data/seen_upbit_announcements.json"
        self.seen_path = Path(seen)
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        self._seen: set[str] = self._load_seen()
        self._bootstrapped = bool(self._seen)
        if not hasattr(self, "_pending"):
            self._pending: set[str] = set()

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
    def extract_bases(title: str) -> list[str]:
        """从标题括号内提取 ticker（去重保序）。"""
        found: list[str] = []
        for m in _TICKER_IN_PARENS.finditer(title or ""):
            base = m.group(1).upper()
            if base in ("KRW", "BTC", "USDT", "USD", "ETH"):
                continue
            if base not in found:
                found.append(base)
        return found

    def _is_listing_title(self, title: str) -> bool:
        if not title:
            return False
        for ex in self.title_exclude:
            if ex and ex in title:
                return False
        # 韩文「유의」类预警
        if "유의" in title and "거래지원" not in title and "Market Support" not in title:
            return False
        matched = any(inc and inc in title for inc in self.title_include)
        if not matched:
            return False
        if self.require_krw:
            # KRW Market / KRW 마켓 / KRW, BTC
            t = title.upper()
            if "KRW" not in t and "원화" not in title:
                return False
        return True

    def _notice_url(self, notice: dict[str, Any]) -> str:
        nid = notice.get("id")
        uuid = notice.get("uuid") or ""
        if nid:
            return f"https://upbit.com/service_center/notice?id={nid}"
        if uuid:
            return f"https://upbit.com/service_center/notice?id={uuid}"
        return "https://upbit.com/service_center/notice"

    def _params(self, *, bust_cache: bool) -> dict[str, Any]:
        params: dict[str, Any] = {
            "os": "web",
            "page": 1,
            "per_page": self.per_page,
            "category": self.category,
        }
        if bust_cache:
            params["_"] = int(time.time() * 1000)
        return params

    def _fetch_via_curl_cffi(self, *, bust_cache: bool, lang: str) -> list[dict[str, Any]]:
        """TLS 指纹伪装，绕过部分 Cloudflare 对机房 IP / 默认 httpx 的拦截。"""
        from curl_cffi import requests as creq

        headers = dict(_BROWSER_HEADERS)
        headers["Accept-Language"] = lang
        kwargs: dict[str, Any] = {
            "params": self._params(bust_cache=bust_cache),
            "headers": headers,
            "impersonate": self.impersonate,
            "timeout": 20,
        }
        if self.proxy:
            kwargs["proxies"] = {"http": self.proxy, "https": self.proxy}
        resp = creq.get(self.API_URL, **kwargs)
        if resp.status_code in (403, 429, 503):
            raise httpx.HTTPStatusError(
                f"Upbit HTTP {resp.status_code}",
                request=httpx.Request("GET", self.API_URL),
                response=httpx.Response(resp.status_code),
            )
        if resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"Upbit HTTP {resp.status_code}",
                request=httpx.Request("GET", self.API_URL),
                response=httpx.Response(resp.status_code),
            )
        return _parse_notices_payload(resp.json())

    def _fetch_via_httpx(
        self,
        client: httpx.Client,
        *,
        bust_cache: bool,
        lang: str,
    ) -> list[dict[str, Any]]:
        headers = dict(_BROWSER_HEADERS)
        headers["Accept-Language"] = lang
        resp = client.get(
            self.API_URL,
            params=self._params(bust_cache=bust_cache),
            headers=headers,
        )
        if resp.status_code in (403, 429, 503):
            raise httpx.HTTPStatusError(
                f"Upbit HTTP {resp.status_code}",
                request=resp.request,
                response=resp,
            )
        resp.raise_for_status()
        return _parse_notices_payload(resp.json())

    def fetch_notices(self, *, client: httpx.Client | None = None) -> list[dict[str, Any]]:
        own = client is None
        client_kwargs: dict[str, Any] = {"timeout": 20.0, "follow_redirects": True}
        if self.proxy and client is None:
            client_kwargs["proxy"] = self.proxy
        c = client or httpx.Client(**client_kwargs)
        last_exc: Exception | None = None
        try:
            # 多策略：curl_cffi TLS 伪装优先；失败再 httpx。带/不带 cache-bust；英/韩语言。
            attempts: list[tuple[bool, str]] = [
                (False, "en-US,en;q=0.9,ko;q=0.8"),
                (True, "en-US,en;q=0.9,ko;q=0.8"),
                (False, "ko-KR,ko;q=0.9,en;q=0.8"),
            ]
            retries = max(1, self.fetch_retries)
            use_cffi = True
            try:
                import curl_cffi  # noqa: F401
            except Exception:
                use_cffi = False

            for attempt in range(retries):
                bust, lang = attempts[attempt % len(attempts)]
                try:
                    if use_cffi:
                        try:
                            notices = self._fetch_via_curl_cffi(bust_cache=bust, lang=lang)
                            return notices
                        except Exception as cffi_exc:
                            last_exc = cffi_exc
                            # 403/硬拦时不再连打 httpx（同一出口 IP 几乎必失败）
                            msg = str(cffi_exc)
                            if "403" in msg or "429" in msg:
                                logger.warning(
                                    "Upbit curl_cffi blocked (attempt %s/%s)%s: %s",
                                    attempt + 1,
                                    retries,
                                    f" via proxy" if self.proxy else "",
                                    cffi_exc,
                                )
                                time.sleep(0.4 * (attempt + 1))
                                continue
                            logger.warning(
                                "Upbit curl_cffi failed (attempt %s/%s, bust=%s): %s",
                                attempt + 1,
                                retries,
                                bust,
                                cffi_exc,
                            )
                    notices = self._fetch_via_httpx(c, bust_cache=bust, lang=lang)
                    return notices
                except Exception as exc:
                    last_exc = exc
                    logger.warning(
                        "Upbit announcements HTTP failed (attempt %s/%s, bust=%s): %s",
                        attempt + 1,
                        retries,
                        bust,
                        exc,
                    )
                    time.sleep(0.5 * (attempt + 1))
            if last_exc:
                raise last_exc
            return []
        finally:
            if own:
                c.close()

    def ingest_notices(self, notices: list[dict[str, Any]]) -> list[UpbitListingEvent]:
        """把已拉取的 notices 写入 seen，并返回新上币事件。"""
        now = datetime.now(timezone.utc)
        # 首次启动：只记 id，避免历史公告全量开仓
        if not self._bootstrapped:
            for n in notices:
                nid = str(n.get("id") or n.get("uuid") or "")
                if nid:
                    self._seen.add(nid)
            self._bootstrapped = True
            self._save_seen()
            logger.info(
                "Upbit listing detector bootstrapped with %d seen notices",
                len(self._seen),
            )
            return []

        events: list[UpbitListingEvent] = []
        dirty = False
        for n in notices:
            nid = str(n.get("id") or n.get("uuid") or "")
            if not nid or nid in self._seen or nid in self._pending:
                continue
            title = str(n.get("title") or "")
            if not self._is_listing_title(title):
                self._seen.add(nid)
                dirty = True
                continue
            bases = self.extract_bases(title)
            if not bases:
                logger.info("Upbit listing notice %s matched but no ticker: %s", nid, title)
                self._seen.add(nid)
                dirty = True
                continue
            # 上币事件先挂起，等告警/开仓成功后再写入 seen，避免 emit 失败后永远不重试。
            self._pending.add(nid)
            url = self._notice_url(n)
            published = _notice_published_at(n)
            for base in bases:
                events.append(
                    UpbitListingEvent(
                        notice_id=nid,
                        base=base,
                        title=title,
                        url=url,
                        detected_at=now,
                        raw=n,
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

    def poll(self, *, client: httpx.Client | None = None) -> list[UpbitListingEvent]:
        if not self.enabled:
            return []
        try:
            notices = self.fetch_notices(client=client)
        except Exception as exc:
            logger.warning("Upbit announcement fetch failed: %s", exc)
            raise
        return self.ingest_notices(notices)
