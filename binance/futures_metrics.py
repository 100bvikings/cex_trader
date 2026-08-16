"""FAPI 杠杆数据。"""

from __future__ import annotations

from typing import Any

import httpx


class FuturesMetricsClient:
    def __init__(self, base_url: str, delay: float = 0.05) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=10.0)

    def close(self) -> None:
        self._client.close()

    def get_funding_rate(self, symbol: str) -> float | None:
        try:
            r = self._client.get(f"{self.base_url}/fapi/v1/premiumIndex", params={"symbol": symbol})
            r.raise_for_status()
            return float(r.json().get("lastFundingRate", 0))
        except Exception:
            return None

    def get_open_interest(self, symbol: str) -> float | None:
        try:
            r = self._client.get(f"{self.base_url}/fapi/v1/openInterest", params={"symbol": symbol})
            r.raise_for_status()
            return float(r.json().get("openInterest", 0))
        except Exception:
            return None

    def score_leverage(self, symbol: str, cfg: dict[str, Any]) -> tuple[float, dict[str, Any]]:
        """返回 (0~100 分, 详情)。"""
        score = 50.0
        details: dict[str, Any] = {}
        fr = self.get_funding_rate(symbol)
        if fr is not None:
            details["funding_rate"] = fr
            hot = cfg.get("funding_rate_hot", 0.001)
            if fr < 0:
                score += 20
            elif fr > hot:
                score -= 10
        return max(0.0, min(100.0, score)), details
