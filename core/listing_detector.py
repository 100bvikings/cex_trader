"""新币公告 + TRADING diff 检测。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx


@dataclass
class ListingEvent:
    event_type: str  # LISTING_ANNOUNCE | LISTING_LIVE
    symbol: str
    market: str
    title: str
    url: str
    detected_at: datetime


class ListingDetector:
    CMS_URL = "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"

    def __init__(self, config: dict[str, Any]) -> None:
        self.cfg = config.get("listing", {})
        self.keywords_en = self.cfg.get("keywords", {}).get("en", [])
        self.keywords_zh = self.cfg.get("keywords", {}).get("zh", [])
        self.seen_path = Path("data/seen_announcements.json")
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        self._seen: set[str] = self._load_seen()

    def _load_seen(self) -> set[str]:
        if self.seen_path.exists():
            return set(json.loads(self.seen_path.read_text()))
        return set()

    def _save_seen(self) -> None:
        self.seen_path.write_text(json.dumps(sorted(self._seen), indent=2))

    def _match_keywords(self, text: str) -> bool:
        text_lower = text.lower()
        for kw in self.keywords_en:
            if kw.lower() in text_lower:
                return True
        for kw in self.keywords_zh:
            if kw in text:
                return True
        return False

    def _extract_symbols(self, text: str, valid: set[str]) -> list[str]:
        found: list[str] = []
        for m in re.finditer(r"\b([A-Z0-9]{2,10})\b", text.upper()):
            sym = f"{m.group(1)}USDT"
            if sym in valid:
                found.append(sym)
        return list(dict.fromkeys(found))

    def poll_announcements(
        self,
        valid_spot: set[str],
        *,
        catalog_id: int = 48,
        page_size: int = 20,
    ) -> list[ListingEvent]:
        events: list[ListingEvent] = []
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    self.CMS_URL,
                    json={"type": 1, "catalogId": catalog_id, "pageNo": 1, "pageSize": page_size},
                )
                resp.raise_for_status()
                articles = resp.json().get("data", {}).get("catalogs", [{}])[0].get("articles", [])
        except Exception:
            return events

        now = datetime.now(timezone.utc)
        for art in articles:
            art_id = str(art.get("id", ""))
            if not art_id or art_id in self._seen:
                continue
            title = art.get("title", "")
            if not self._match_keywords(title):
                continue
            self._seen.add(art_id)
            for sym in self._extract_symbols(title, valid_spot):
                code = art.get("code", "")
                url = f"https://www.binance.com/en/support/announcement/{code}" if code else ""
                events.append(
                    ListingEvent(
                        event_type="LISTING_ANNOUNCE",
                        symbol=sym,
                        market="spot",
                        title=title,
                        url=url,
                        detected_at=now,
                    )
                )
        self._save_seen()
        return events

    def check_new_trading(self, symbol: str, market: str = "spot") -> ListingEvent | None:
        return ListingEvent(
            event_type="LISTING_LIVE",
            symbol=symbol,
            market=market,
            title=f"New TRADING: {symbol}",
            url=f"https://www.binance.com/zh-CN/trade/{symbol.replace('USDT', '')}_USDT",
            detected_at=datetime.now(timezone.utc),
        )
