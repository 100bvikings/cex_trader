"""多交易所账户摘要（余额）— UI / API 统一结构。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from exchanges.types import ExchangeId

logger = logging.getLogger(__name__)


@dataclass
class VenueBalance:
    """单币种余额（统一字段，便于前端展示）。"""

    asset: str
    free: float
    locked: float = 0.0

    @property
    def total(self) -> float:
        return self.free + self.locked


@dataclass
class VenueAccountSummary:
    exchange: ExchangeId
    demo: bool
    connected: bool
    error: str | None = None
    equity_usdt: float | None = None
    spot_usdt: float | None = None
    futures_usdt: float | None = None
    balances: list[VenueBalance] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["exchange"] = self.exchange.value
        d["balances"] = [
            {
                "asset": b.asset,
                "free": b.free,
                "locked": b.locked,
                "total": b.total,
            }
            for b in self.balances
        ]
        return d


def fetch_okx_account(trading_client: Any) -> VenueAccountSummary:
    """OKX GET /api/v5/account/balance。"""
    demo = bool(getattr(trading_client, "demo", True))
    try:
        path = "/api/v5/account/balance"
        body = ""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        prehash = f"{ts}GET{path}{body}"
        sign = base64.b64encode(
            hmac.new(
                trading_client.api_secret.encode(),
                prehash.encode(),
                hashlib.sha256,
            ).digest()
        ).decode()
        headers = {
            "OK-ACCESS-KEY": trading_client.api_key,
            "OK-ACCESS-SIGN": sign,
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": trading_client.passphrase,
            "Content-Type": "application/json",
        }
        if demo:
            headers["x-simulated-trading"] = "1"
        with httpx.Client(timeout=20.0) as c:
            resp = c.get(f"{trading_client.base_url}{path}", headers=headers)
            data = resp.json()
        if str(data.get("code")) != "0":
            return VenueAccountSummary(
                exchange=ExchangeId.OKX,
                demo=demo,
                connected=False,
                error=str(data.get("msg") or data),
            )
        row0 = (data.get("data") or [{}])[0]
        details = row0.get("details") or []
        bals: list[VenueBalance] = []
        spot_usdt = 0.0
        for r in details:
            ccy = str(r.get("ccy") or "").upper()
            if not ccy:
                continue
            free = float(r.get("availBal") or 0)
            frozen = float(r.get("frozenBal") or 0)
            eq = float(r.get("eq") or 0)
            if free <= 0 and frozen <= 0 and eq <= 0:
                continue
            bals.append(VenueBalance(asset=ccy, free=free, locked=frozen))
            if ccy == "USDT":
                spot_usdt = free
        equity = float(row0.get("totalEq") or 0) or None
        return VenueAccountSummary(
            exchange=ExchangeId.OKX,
            demo=demo,
            connected=True,
            equity_usdt=equity,
            spot_usdt=spot_usdt,
            futures_usdt=None,
            balances=sorted(bals, key=lambda b: b.total, reverse=True)[:30],
        )
    except Exception as exc:
        logger.warning("OKX account fetch failed: %s", exc)
        return VenueAccountSummary(
            exchange=ExchangeId.OKX,
            demo=demo,
            connected=False,
            error=str(exc),
        )


def fetch_bitget_account(trading_client: Any) -> VenueAccountSummary:
    """Bitget GET /api/v2/spot/account/assets。"""
    demo = bool(getattr(trading_client, "demo", True))
    try:
        path = "/api/v2/spot/account/assets"
        body = ""
        ts = str(int(time.time() * 1000))
        msg = f"{ts}GET{path}{body}"
        sign = base64.b64encode(
            hmac.new(
                trading_client.api_secret.encode(),
                msg.encode(),
                hashlib.sha256,
            ).digest()
        ).decode()
        headers = {
            "ACCESS-KEY": trading_client.api_key,
            "ACCESS-SIGN": sign,
            "ACCESS-TIMESTAMP": ts,
            "ACCESS-PASSPHRASE": trading_client.passphrase,
            "Content-Type": "application/json",
            "locale": "en-US",
        }
        if demo:
            headers["paptrading"] = "1"
        with httpx.Client(timeout=20.0) as c:
            resp = c.get(f"{trading_client.base_url}{path}", headers=headers)
            data = resp.json()
        if str(data.get("code")) not in ("00000", "0"):
            return VenueAccountSummary(
                exchange=ExchangeId.BITGET,
                demo=demo,
                connected=False,
                error=str(data.get("msg") or data),
            )
        rows = data.get("data") or []
        bals: list[VenueBalance] = []
        spot_usdt = 0.0
        for r in rows:
            coin = str(r.get("coin") or "").upper()
            if not coin:
                continue
            free = float(r.get("available") or 0)
            frozen = float(r.get("frozen") or r.get("locked") or 0)
            if free <= 0 and frozen <= 0:
                continue
            bals.append(VenueBalance(asset=coin, free=free, locked=frozen))
            if coin == "USDT":
                spot_usdt = free
        equity = spot_usdt  # spot-only for now
        return VenueAccountSummary(
            exchange=ExchangeId.BITGET,
            demo=demo,
            connected=True,
            equity_usdt=equity if bals else 0.0,
            spot_usdt=spot_usdt,
            futures_usdt=None,
            balances=sorted(bals, key=lambda b: b.total, reverse=True)[:30],
        )
    except Exception as exc:
        logger.warning("Bitget account fetch failed: %s", exc)
        return VenueAccountSummary(
            exchange=ExchangeId.BITGET,
            demo=demo,
            connected=False,
            error=str(exc),
        )


def fetch_binance_account(config: dict[str, Any]) -> VenueAccountSummary:
    """复用 trading.exchange_balances（Demo/Live）。"""
    from trading.exchange_balances import fetch_exchange_total_equity, fetch_exchange_wallets
    from trading.mode_util import is_binance_demo, trading_mode

    demo = is_binance_demo(config) or trading_mode(config) != "live"
    try:
        wallets = fetch_exchange_wallets(config) or {}
        equity_snap = fetch_exchange_total_equity(config) or {}
        spot = float(wallets.get("spot") or equity_snap.get("spot") or 0)
        fut = float(wallets.get("usdt_m") or equity_snap.get("futures") or 0)
        total = float(equity_snap.get("total") or (spot + fut))
        bals = [VenueBalance(asset="USDT", free=spot, locked=0.0)]
        if fut > 0:
            bals.append(VenueBalance(asset="USDT-M", free=fut, locked=0.0))
        connected = bool(wallets) or bool(equity_snap)
        return VenueAccountSummary(
            exchange=ExchangeId.BINANCE,
            demo=demo,
            connected=connected,
            equity_usdt=total if connected else None,
            spot_usdt=spot if connected else None,
            futures_usdt=fut if connected else None,
            balances=bals if connected else [],
            error=None if connected else "binance balance unavailable",
        )
    except Exception as exc:
        logger.warning("Binance account fetch failed: %s", exc)
        return VenueAccountSummary(
            exchange=ExchangeId.BINANCE,
            demo=demo,
            connected=False,
            error=str(exc),
        )
