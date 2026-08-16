"""Spot / USDT-M 交易对快照与 diff。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx


class SymbolRegistry:
    def __init__(self, snapshot_path: str | Path = "data/symbols_snapshot.json") -> None:
        self.path = Path(snapshot_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._snapshot: dict[str, set[str]] = {"spot": set(), "usdt_m": set()}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            data = json.loads(self.path.read_text())
            self._snapshot = {k: set(v) for k, v in data.items()}

    def save(self) -> None:
        data = {k: sorted(v) for k, v in self._snapshot.items()}
        self.path.write_text(json.dumps(data, indent=2))

    @staticmethod
    def fetch_spot_symbols(client: httpx.Client, base_url: str) -> set[str]:
        resp = client.get(f"{base_url.rstrip('/')}/api/v3/exchangeInfo")
        resp.raise_for_status()
        symbols: set[str] = set()
        for s in resp.json().get("symbols", []):
            if s.get("status") == "TRADING" and s.get("quoteAsset") == "USDT":
                symbols.add(s["symbol"])
        return symbols

    @staticmethod
    def fetch_futures_symbols(client: httpx.Client, base_url: str) -> set[str]:
        resp = client.get(f"{base_url.rstrip('/')}/fapi/v1/exchangeInfo")
        resp.raise_for_status()
        symbols: set[str] = set()
        for s in resp.json().get("symbols", []):
            if s.get("status") == "TRADING" and s.get("quoteAsset") == "USDT":
                symbols.add(s["symbol"])
        return symbols

    def diff(self, market: str, current: set[str]) -> set[str]:
        prev = self._snapshot.get(market, set())
        new_syms = current - prev
        self._snapshot[market] = current
        self.save()
        return new_syms

    def get_snapshot(self, market: str) -> set[str]:
        return set(self._snapshot.get(market, set()))
