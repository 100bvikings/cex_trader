"""从 OKX 成交明细重建现货加权成本（openAvgPx 常为空时的回退）。"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

# 进程内短缓存，避免持仓页轮询打爆 fills-history
_CACHE: dict[str, Any] = {"ts": 0.0, "basis": {}, "demo": None}
_CACHE_TTL_SEC = 45.0


def _ms_to_iso(ts: Any) -> str:
    try:
        ms = int(float(ts))
    except (TypeError, ValueError):
        return ""
    if ms <= 0:
        return ""
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()


def spot_basis_from_okx_fills(fills: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按平均成本法回放 SPOT fills → symbol 成本。

    buys 增加成本与数量；sells 按当前均价减仓。
    """
    rows = sorted(
        fills or [],
        key=lambda r: int(float(r.get("fillTime") or r.get("ts") or 0) or 0),
    )
    state: dict[str, dict[str, Any]] = {}
    for f in rows:
        inst = str(f.get("instId") or "")
        parts = inst.split("-")
        if len(parts) < 2 or parts[1].upper() != "USDT":
            continue
        if str(f.get("instType") or "SPOT").upper() not in ("SPOT", ""):
            continue
        base = parts[0].upper()
        if not base:
            continue
        symbol = f"{base}USDT"
        try:
            px = float(f.get("fillPx") or 0)
            sz = float(f.get("fillSz") or 0)
        except (TypeError, ValueError):
            continue
        if px <= 0 or sz <= 0:
            continue
        side = str(f.get("side") or "").lower()
        fee_ccy = str(f.get("feeCcy") or "").upper()
        try:
            fee = float(f.get("fee") or 0)
        except (TypeError, ValueError):
            fee = 0.0
        bucket = state.setdefault(
            symbol,
            {"qty": 0.0, "cost": 0.0, "peak_price": 0.0, "entry_time": ""},
        )
        entry_iso = _ms_to_iso(f.get("fillTime") or f.get("ts"))
        if side == "buy":
            # 手续费扣 base 时净持仓减少
            net = sz
            if fee_ccy == base and fee < 0:
                net = max(0.0, sz + fee)
            bucket["cost"] = float(bucket["cost"]) + px * sz
            bucket["qty"] = float(bucket["qty"]) + net
            if px > float(bucket["peak_price"] or 0):
                bucket["peak_price"] = px
            if entry_iso and (
                not bucket["entry_time"] or entry_iso < str(bucket["entry_time"])
            ):
                bucket["entry_time"] = entry_iso
        elif side == "sell":
            qty = float(bucket["qty"] or 0)
            cost = float(bucket["cost"] or 0)
            if qty <= 0 or cost <= 0:
                continue
            avg = cost / qty
            sold = min(sz, qty)
            bucket["qty"] = qty - sold
            bucket["cost"] = avg * float(bucket["qty"])
            if float(bucket["qty"]) <= 1e-12:
                bucket["qty"] = 0.0
                bucket["cost"] = 0.0

    out: dict[str, dict[str, Any]] = {}
    for symbol, b in state.items():
        qty = float(b["qty"] or 0)
        cost = float(b["cost"] or 0)
        if qty <= 1e-12 or cost <= 0:
            continue
        out[symbol] = {
            "entry_price": cost / qty,
            "entry_cost_usdt": cost,
            "peak_price": float(b["peak_price"] or 0) or (cost / qty),
            "entry_time": b.get("entry_time") or "",
            "source": "okx_fills",
        }
    return out


def fetch_okx_spot_fill_basis(trading_client: Any, *, limit: int = 100) -> dict[str, dict[str, Any]]:
    """拉 OKX fills-history 并重建成本；带短缓存。"""
    demo = bool(getattr(trading_client, "demo", True))
    now = time.monotonic()
    if (
        _CACHE.get("demo") is demo
        and now - float(_CACHE.get("ts") or 0) < _CACHE_TTL_SEC
        and isinstance(_CACHE.get("basis"), dict)
    ):
        return dict(_CACHE["basis"])

    fills: list[dict[str, Any]] = []
    try:
        get_hist = getattr(trading_client, "get_spot_fills_history", None)
        if not callable(get_hist):
            return {}
        fills = list(get_hist(limit=limit) or [])
        # 简单翻页：最多再拉 2 页
        after = fills[-1].get("billId") if fills else None
        pages = 0
        while after and pages < 2:
            more = list(get_hist(limit=limit, after=str(after)) or [])
            if not more:
                break
            fills.extend(more)
            after = more[-1].get("billId")
            pages += 1
    except Exception as exc:
        logger.info("OKX fills-history cost basis failed: %s", exc)
        return {}

    basis = spot_basis_from_okx_fills(fills)
    _CACHE["ts"] = now
    _CACHE["demo"] = demo
    _CACHE["basis"] = basis
    return dict(basis)
