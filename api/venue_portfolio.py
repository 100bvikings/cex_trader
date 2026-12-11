"""非币安所：用账户余额合成总览 holdings / 持仓列表。"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from trading.exchange_balances import USD_STABLE_ASSETS
from trading.fees import spot_fee_rate, unrealized_pnl

logger = logging.getLogger(__name__)

# 粉尘：名义过小不进持仓列表
_MIN_SPOT_NOTIONAL = 1.0

# 合成持仓时排除的「非交易」资产标签
_CASH_LABELS = frozenset({"USDT-M"}) | USD_STABLE_ASSETS

# 进程内峰值标记价（venue:symbol → peak mark），弥补无本地仓位镜像时的峰值追踪
_VENUE_PEAK_MARK: dict[str, float] = {}


def is_cash_asset(asset: str) -> bool:
    return str(asset or "").upper() in _CASH_LABELS


def _base_symbol(asset: str) -> str:
    a = str(asset or "").upper()
    if a in _CASH_LABELS:
        return a
    return f"{a}USDT"


def _opt_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    # 个别 SDK/类型把 OKX 字段标成数组
    if isinstance(raw, (list, tuple)):
        if not raw:
            return None
        raw = raw[0]
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def venue_spot_basis_state_key(venue: str) -> str:
    return f"venue_spot_basis:{(venue or '').lower()}"


def load_persisted_venue_spot_basis(conn: sqlite3.Connection, venue: str) -> dict[str, dict[str, Any]]:
    """从 runtime_state 读取持久化成本（首次观察 / 24h 开盘回退）。"""
    row = conn.execute(
        "SELECT value_json FROM runtime_state WHERE key=?",
        (venue_spot_basis_state_key(venue),),
    ).fetchone()
    if not row:
        return {}
    try:
        import json

        data = json.loads(row["value_json"] if isinstance(row, sqlite3.Row) else row[0])
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_persisted_venue_spot_basis(
    conn: sqlite3.Connection,
    venue: str,
    basis: dict[str, dict[str, Any]],
) -> None:
    import json
    from datetime import datetime

    conn.execute(
        """INSERT INTO runtime_state (key, value_json, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET
             value_json=excluded.value_json,
             updated_at=excluded.updated_at""",
        (
            venue_spot_basis_state_key(venue),
            json.dumps(basis),
            datetime.utcnow().isoformat(),
        ),
    )


def _track_peak_mark(venue: str, symbol: str, mark: float, *floors: float) -> float:
    key = f"{str(venue).lower()}:{str(symbol).upper()}"
    peak = max([_VENUE_PEAK_MARK.get(key, 0.0), mark, *[f for f in floors if f > 0]])
    if peak > 0:
        _VENUE_PEAK_MARK[key] = peak
    return peak


def load_venue_spot_trade_basis(
    conn: sqlite3.Connection,
    *,
    venue: str,
) -> dict[str, dict[str, Any]]:
    """从 mode=venue 的买入成交重建加权成本 / 峰值成交价 / 最早入场时间。"""
    rows = conn.execute(
        """
        SELECT symbol, side, price, quantity, cost_usdt, signal_time
        FROM trade_records
        WHERE LOWER(COALESCE(exchange, '')) = ?
          AND LOWER(COALESCE(market, 'spot')) = 'spot'
          AND LOWER(COALESCE(mode, '')) = 'venue'
        ORDER BY id ASC
        """,
        (str(venue).lower(),),
    ).fetchall()
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        symbol = str(r["symbol"] or "").upper()
        if not symbol:
            continue
        side = str(r["side"] or "").lower()
        if side not in ("buy", "long"):
            continue
        price = float(r["price"] or 0)
        qty = float(r["quantity"] or 0)
        cost = float(r["cost_usdt"] or 0)
        if qty <= 0 and (price <= 0 or cost <= 0):
            continue
        if cost <= 0 and price > 0 and qty > 0:
            cost = price * qty
        if qty <= 0 and price > 0 and cost > 0:
            qty = cost / price
        if qty <= 0 or cost <= 0:
            continue
        bucket = agg.setdefault(
            symbol,
            {
                "qty": 0.0,
                "cost": 0.0,
                "peak_price": 0.0,
                "entry_time": str(r["signal_time"] or "") or "",
            },
        )
        bucket["qty"] += qty
        bucket["cost"] += cost
        if price > float(bucket["peak_price"] or 0):
            bucket["peak_price"] = price
        st = str(r["signal_time"] or "")
        if st and (not bucket["entry_time"] or st < bucket["entry_time"]):
            bucket["entry_time"] = st

    out: dict[str, dict[str, Any]] = {}
    for symbol, b in agg.items():
        qty = float(b["qty"] or 0)
        cost = float(b["cost"] or 0)
        if qty <= 0 or cost <= 0:
            continue
        out[symbol] = {
            "entry_price": cost / qty,
            "entry_cost_usdt": cost,
            "peak_price": float(b["peak_price"] or 0) or (cost / qty),
            "entry_time": b.get("entry_time") or "",
        }
    return out


def enrich_balance_rows(
    config: dict[str, Any],
    *,
    venue: str,
    balances: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """为每条余额补 price / value_usdt / symbol。稳定币 1:1；其它币拉所内 ticker。"""
    from api.venue_market import get_venue_ticker

    out: list[dict[str, Any]] = []
    for raw in balances or []:
        asset = str(raw.get("asset") or "").upper()
        if not asset:
            continue
        qty = float(raw.get("total") or 0)
        if qty <= 0:
            continue
        free = float(raw.get("free") or 0)
        locked = float(raw.get("locked") or 0)

        # 账户层若已带 USDT 估值（OKX eqUsd / Bitget usdValue）优先用
        preset = raw.get("value_usdt")
        if preset is not None:
            try:
                preset_v = float(preset)
            except (TypeError, ValueError):
                preset_v = None
        else:
            preset_v = None

        open_24h = 0.0
        high_24h = 0.0
        if is_cash_asset(asset):
            price = 1.0
            value = float(preset_v) if preset_v is not None and preset_v > 0 else qty
            symbol = asset
        else:
            symbol = _base_symbol(asset)
            avg_entry = _opt_float(raw.get("avg_entry_price"))
            # 已有交易所估值（OKX eqUsd / Bitget usdValue）时不要逐币打 ticker：
            # 否则 N 次全市场 tickers 易 429，拖垮 /api/portfolio 与持仓页。
            # 仅在「无估值」或「无成本且名义足够进持仓」时补行情。
            need_ticker = preset_v is None or preset_v <= 0
            if (
                not need_ticker
                and (avg_entry is None or avg_entry <= 0)
                and float(preset_v or 0) >= _MIN_SPOT_NOTIONAL
            ):
                need_ticker = True
            ticker_px = 0.0
            if need_ticker:
                ticker = get_venue_ticker(
                    config, venue=venue, symbol=symbol, market="spot"
                )
                open_24h = float((ticker or {}).get("open_24h") or 0)
                high_24h = float((ticker or {}).get("high_24h") or 0)
                ticker_px = float((ticker or {}).get("price") or 0)
            if preset_v is not None and preset_v > 0 and qty > 0:
                value = preset_v
                price = value / qty
            else:
                price = ticker_px
                value = qty * price if price > 0 else 0.0

        row: dict[str, Any] = {
            "asset": asset,
            "symbol": symbol,
            "quantity": qty,
            "free": free,
            "locked": locked,
            "price": price,
            "value_usdt": round(value, 2),
            "exchange": venue,
        }
        if open_24h > 0:
            row["open_24h"] = open_24h
        if high_24h > 0:
            row["high_24h"] = high_24h
        avg_entry = _opt_float(raw.get("avg_entry_price"))
        if avg_entry is not None and avg_entry > 0:
            row["avg_entry_price"] = avg_entry
        spot_upl = _opt_float(raw.get("spot_upl_usdt"))
        if spot_upl is not None:
            row["spot_upl_usdt"] = spot_upl
        spot_upl_ratio = _opt_float(raw.get("spot_upl_ratio"))
        if spot_upl_ratio is not None:
            row["spot_upl_ratio"] = spot_upl_ratio
        out.append(row)
    return out


def build_venue_holdings(
    config: dict[str, Any],
    *,
    venue: str,
    account_row: dict[str, Any],
) -> dict[str, Any]:
    """总览用：带金额与权重的 holdings + 现金/权益拆分。"""
    balances = account_row.get("balances") or []
    rows = enrich_balance_rows(config, venue=venue, balances=balances)

    cash = 0.0
    positions_value = 0.0
    holdings: list[dict[str, Any]] = []
    for row in rows:
        asset = row["asset"]
        value = float(row["value_usdt"] or 0)
        if is_cash_asset(asset):
            cash += value
        else:
            # 无行情的粉尘跳过，避免右侧一堆 0% / $0
            if value <= 0:
                continue
            positions_value += value
        holdings.append(
            {
                "symbol": row["symbol"],
                "quantity": row["quantity"],
                "price": row["price"],
                "value_usdt": value,
                "weight_pct": 0.0,
                "exchange": venue,
            }
        )

    reported_equity = account_row.get("equity_usdt")
    try:
        reported = float(reported_equity) if reported_equity is not None else 0.0
    except (TypeError, ValueError):
        reported = 0.0
    valued_total = cash + positions_value
    # Bitget 等所 equity 可能只报了 USDT；有标价资产时用合计覆盖
    total = max(reported, valued_total)
    if total <= 0:
        total = valued_total

    # 权重按「已展示持仓合计」算，避免右侧百分比加总对不上进度条
    weight_base = valued_total if valued_total > 0 else total
    for h in holdings:
        h["weight_pct"] = (
            round(float(h["value_usdt"]) / weight_base * 100, 1) if weight_base else 0.0
        )

    holdings.sort(key=lambda h: float(h["value_usdt"]), reverse=True)

    fut = account_row.get("futures_usdt")
    try:
        fut_v = float(fut) if fut is not None else 0.0
    except (TypeError, ValueError):
        fut_v = 0.0

    open_n = sum(
        1
        for h in holdings
        if not is_cash_asset(str(h.get("symbol") or ""))
        and float(h.get("value_usdt") or 0) >= _MIN_SPOT_NOTIONAL
    )
    return {
        "venue": venue,
        "cash_usdt": round(cash, 2),
        "total_usdt": round(total, 2),
        "positions_value_usdt": round(positions_value, 2),
        "open_positions": open_n,
        "wallets": {"spot": round(cash, 2), "usdt_m": round(fut_v, 2)},
        "spot_equity_usdt": round(cash + positions_value, 2),
        "futures_equity_usdt": round(fut_v, 2),
        "holdings": holdings,
        "connected": bool(account_row.get("connected")),
        "demo": bool(account_row.get("demo")),
        "error": account_row.get("error"),
    }


def build_venue_open_positions(
    config: dict[str, Any],
    *,
    venue: str,
    account_row: dict[str, Any],
    min_notional: float = _MIN_SPOT_NOTIONAL,
    trade_basis: dict[str, dict[str, Any]] | None = None,
    persisted_basis: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """持仓页：非稳定币余额合成开仓视图（不含 USD/USDT 等现金）。

    成本优先序：
    1) OKX 账户 openAvgPx / spotUpl*
    2) fills / 本地 venue 买入成交加权成本
    3) 持久化成本（首次观察）
    4) 24h 开盘价（Demo 赠币无成交时）
    5) 现价种子并持久化（后续行情变动可算盈亏）
    """
    from datetime import datetime, timedelta, timezone

    balances = account_row.get("balances") or []
    rows = enrich_balance_rows(config, venue=venue, balances=balances)
    basis_map = trade_basis or {}
    persisted = persisted_basis if persisted_basis is not None else {}
    fee_rate = spot_fee_rate(config)
    out: list[dict[str, Any]] = []
    pid = -1
    live_symbols: set[str] = set()
    for row in rows:
        if is_cash_asset(row["asset"]):
            continue
        qty = float(row["quantity"] or 0)
        price = float(row["price"] or 0)
        value = float(row["value_usdt"] or 0)
        if qty <= 0 or price <= 0 or value < min_notional:
            continue

        symbol = str(row["symbol"])
        live_symbols.add(symbol)
        basis = basis_map.get(symbol) or {}
        stored = persisted.get(symbol) or {}
        avg_entry = _opt_float(row.get("avg_entry_price"))
        entry_price = 0.0
        entry_cost = 0.0
        entry_time = ""
        trade_peak = 0.0
        has_cost_basis = False
        source = ""

        if avg_entry is not None and avg_entry > 0:
            entry_price = avg_entry
            entry_cost = avg_entry * qty
            entry_time = str(
                basis.get("entry_time") or stored.get("entry_time") or ""
            )
            trade_peak = float(basis.get("peak_price") or stored.get("peak_price") or 0)
            has_cost_basis = True
            source = "exchange_avg"
        elif basis and float(basis.get("entry_price") or 0) > 0:
            entry_price = float(basis.get("entry_price") or 0)
            entry_cost = entry_price * qty
            entry_time = str(basis.get("entry_time") or "")
            trade_peak = float(basis.get("peak_price") or 0)
            has_cost_basis = True
            source = str(basis.get("source") or "trades")
        elif float(stored.get("entry_price") or 0) > 0:
            entry_price = float(stored.get("entry_price") or 0)
            entry_cost = entry_price * qty
            entry_time = str(stored.get("entry_time") or "")
            trade_peak = float(stored.get("peak_price") or 0)
            has_cost_basis = True
            source = str(stored.get("source") or "persisted")
        else:
            open24 = float(row.get("open_24h") or 0)
            high24 = float(row.get("high_24h") or 0)
            if open24 > 0:
                entry_price = open24
                entry_cost = open24 * qty
                trade_peak = max(high24, price, open24)
                entry_time = (
                    datetime.now(timezone.utc) - timedelta(hours=24)
                ).isoformat()
                has_cost_basis = True
                source = "open24h"
            else:
                # 无任何成本：用现价种子，之后持久化跟踪
                entry_price = price
                entry_cost = value
                trade_peak = price
                entry_time = datetime.now(timezone.utc).isoformat()
                has_cost_basis = True
                source = "seed_mark"

        if entry_cost <= 0:
            entry_cost = entry_price * qty

        # OKX 直接给的未实现盈亏优先；真实成交用手续费模型；合成成本只看价差
        spot_upl = _opt_float(row.get("spot_upl_usdt"))
        spot_upl_ratio = _opt_float(row.get("spot_upl_ratio"))
        if (
            source == "exchange_avg"
            and spot_upl is not None
            and avg_entry is not None
            and avg_entry > 0
        ):
            pnl_usdt = float(spot_upl)
            if spot_upl_ratio is not None:
                ratio = float(spot_upl_ratio)
                pnl_pct = ratio * 100.0 if abs(ratio) <= 5 else ratio
            else:
                pnl_pct = (pnl_usdt / entry_cost * 100.0) if entry_cost else 0.0
        elif source in ("trades", "okx_fills"):
            pnl_usdt, pnl_pct = unrealized_pnl(entry_cost, qty, price, fee_rate)
        else:
            pnl_usdt = (price - entry_price) * qty
            pnl_pct = (
                ((price - entry_price) / entry_price) * 100.0 if entry_price else 0.0
            )

        peak_price = _track_peak_mark(venue, symbol, price, entry_price, trade_peak)
        if not entry_time:
            entry_time = datetime.now(timezone.utc).isoformat()

        # 写回持久化（真实成交成本可覆盖种子/24h）
        if source in ("exchange_avg", "trades", "okx_fills", "open24h", "seed_mark", "persisted"):
            prev_peak = float(stored.get("peak_price") or 0)
            persisted[symbol] = {
                "entry_price": float(entry_price),
                "peak_price": max(peak_price, prev_peak),
                "entry_time": entry_time,
                "source": source if source != "persisted" else stored.get("source") or source,
            }

        out.append(
            {
                "id": pid,
                "symbol": symbol,
                "market": "spot",
                "exchange": venue,
                "entry_price": round(entry_price, 8),
                "entry_cost_usdt": round(entry_cost, 4),
                "quantity": qty,
                "free_quantity": float(row.get("free") or qty),
                "peak_price": round(peak_price, 8),
                "entry_time": entry_time,
                "mark_price": price,
                "value_usdt": round(value, 2),
                "pnl_usdt": round(pnl_usdt, 4),
                "pnl_pct": round(pnl_pct, 4),
                "exchange_sourced": True,
                "local_mirrored": False,
                "cost_source": source,
            }
        )
        pid -= 1

    # 清掉已平仓符号，避免脏成本
    for sym in list(persisted.keys()):
        if sym not in live_symbols:
            persisted.pop(sym, None)
    return out
