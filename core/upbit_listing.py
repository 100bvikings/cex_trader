"""Upbit 上币公告监控 → 提取 ticker，供币安强制开仓。"""

from __future__ import annotations

import json
import logging
import re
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
    "신규 거래지원",
    "거래지원 안내",
)
_DEFAULT_EXCLUDE = (
    "Investment Warning",
    "유의 촉구",
    "유의 종목",
    "거래지원 종료",
    "Termination of",
    "Delisting",
)


@dataclass
class UpbitListingEvent:
    notice_id: str
    base: str
    title: str
    url: str
    detected_at: datetime
    raw: dict[str, Any] | None = None


def format_upbit_telegram(
    *,
    title: str,
    url: str,
    rows: list[tuple[str, bool, bool]],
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
            action = "币安无交易对·仅告警"
        lines.append(
            f"• {symbol}  spot={'Y' if on_spot else 'N'}  "
            f"futures={'Y' if on_fut else 'N'}  ({action})"
        )
    if url:
        lines.append(url)
    return "\n".join(lines)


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
        self.require_krw = bool(self.cfg.get("require_krw_market", True))
        self.title_include = list(self.cfg.get("title_include") or _DEFAULT_INCLUDE)
        self.title_exclude = list(self.cfg.get("title_exclude") or _DEFAULT_EXCLUDE)
        seen = self.cfg.get("seen_path") or "data/seen_upbit_announcements.json"
        self.seen_path = Path(seen)
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        self._seen: set[str] = self._load_seen()
        self._bootstrapped = bool(self._seen)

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

    def fetch_notices(self, *, client: httpx.Client | None = None) -> list[dict[str, Any]]:
        import time

        own = client is None
        c = client or httpx.Client(timeout=15.0)
        try:
            # CDN 常有 max-age≈1s；加随机参数降低 HIT 旧数据概率
            resp = c.get(
                self.API_URL,
                params={
                    "os": "web",
                    "page": 1,
                    "per_page": self.per_page,
                    "category": self.category,
                    "_": int(time.time() * 1000),
                },
                headers={
                    "Accept": "application/json",
                    "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
                    "Cache-Control": "no-cache",
                },
            )
            resp.raise_for_status()
            data = resp.json().get("data") or {}
            notices = data.get("notices") or data.get("list") or []
            return list(notices)
        finally:
            if own:
                c.close()

    def poll(self, *, client: httpx.Client | None = None) -> list[UpbitListingEvent]:
        if not self.enabled:
            return []
        try:
            notices = self.fetch_notices(client=client)
        except Exception as exc:
            logger.warning("Upbit announcement fetch failed: %s", exc)
            return []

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
            if not nid or nid in self._seen:
                continue
            self._seen.add(nid)
            dirty = True
            title = str(n.get("title") or "")
            if not self._is_listing_title(title):
                continue
            bases = self.extract_bases(title)
            if not bases:
                logger.info("Upbit listing notice %s matched but no ticker: %s", nid, title)
                continue
            url = self._notice_url(n)
            for base in bases:
                events.append(
                    UpbitListingEvent(
                        notice_id=nid,
                        base=base,
                        title=title,
                        url=url,
                        detected_at=now,
                        raw=n,
                    )
                )
        if dirty:
            self._save_seen()
        return events
