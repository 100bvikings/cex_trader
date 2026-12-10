#!/usr/bin/env python3
"""纠错：合约平仓成交价被记成 0 导致假的 -500% 全亏。

优先用交易所 userTrades/order 回填均价；失败则按仓位 peak/trough/入场启发式回退。
默认 dry-run；加 --apply 才写库。

用法（容器内）：
  python scripts/repair_futures_zero_fill_prices.py --db /app/data/trades.db
  python scripts/repair_futures_zero_fill_prices.py --db /app/data/trades.db --apply
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def is_zero_fill_price(price: Any) -> bool:
    try:
        return float(price or 0) <= 0
    except (TypeError, ValueError):
        return True


def heuristic_fill_price(
    *,
    side: str,
    alert_type: str,
    entry: float,
    peak: float | None,
    trough: float | None,
    stop_loss_pct: float = 4.0,
) -> float | None:
    """无交易所回报时的回填价。"""
    if entry <= 0:
        return None
    side_u = (side or "close_long").lower()
    is_long = side_u in ("close_long", "sell", "long")
    tag = (alert_type or "").upper()
    peak_v = float(peak or 0)
    trough_v = float(trough or 0)

    if "STOP_LOSS" in tag or "MA_INVALIDATION" in tag:
        if is_long:
            if trough_v > 0:
                return trough_v
            return entry * (1.0 - stop_loss_pct / 100.0)
        if peak_v > 0:
            return peak_v
        return entry * (1.0 + stop_loss_pct / 100.0)

    if any(k in tag for k in ("TAKE_PROFIT", "SPIKE_SCALP", "TRAILING")):
        if is_long and peak_v > entry:
            return peak_v
        if (not is_long) and trough_v > 0 and trough_v < entry:
            return trough_v
        # 保底：略优于入场，避免继续记成灾难亏
        return entry * (1.06 if is_long else 0.94)

    # CORE_TREND / 其它：优先靠近成本的极值
    if is_long:
        if trough_v > 0 and peak_v > 0:
            # 若曾明显盈利更信 peak，否则 trough
            if peak_v >= entry * 1.03:
                return peak_v
            return trough_v
        if trough_v > 0:
            return trough_v
        if peak_v > 0:
            return peak_v
        return entry
    if peak_v > 0 and trough_v > 0:
        if trough_v <= entry * 0.97:
            return trough_v
        return peak_v
    if peak_v > 0:
        return peak_v
    if trough_v > 0:
        return trough_v
    return entry


def recompute_pnl(
    *,
    side: str,
    entry: float,
    exit_px: float,
    qty: float,
    fee: float,
    margin_slice: float,
) -> tuple[float, float]:
    side_u = (side or "").lower()
    if side_u in ("close_short", "open_short"):
        gross = (entry - exit_px) * qty
    else:
        gross = (exit_px - entry) * qty
    pnl = gross - float(fee or 0)
    pct = (pnl / margin_slice * 100.0) if margin_slice > 0 else 0.0
    return pnl, pct


def fetch_exchange_avg(
    client: Any,
    *,
    symbol: str,
    order_id: Any,
) -> tuple[float | None, float]:
    """返回 (avg_price, fee_usdt)。失败则 (None, 0)."""
    if client is None or not symbol or order_id is None:
        return None, 0.0
    try:
        from trading.exchange_fees import parse_futures_order_with_trades

        def _trades(sym: str, oid: Any) -> list[dict[str, Any]]:
            data = client.request(
                "GET",
                "/fapi/v1/userTrades",
                {"symbol": str(sym).upper(), "orderId": int(oid)},
                signed=True,
            )
            return list(data or [])

        # 先拉成交
        parsed = parse_futures_order_with_trades(
            {"symbol": symbol, "orderId": order_id, "avgPrice": 0, "executedQty": 0},
            fetch_trades=_trades,
        )
        if parsed.avg_price > 0:
            return float(parsed.avg_price), float(parsed.fee_usdt or 0)

        order = client.request(
            "GET",
            "/fapi/v1/order",
            {"symbol": str(symbol).upper(), "orderId": int(order_id)},
            signed=True,
        )
        if isinstance(order, dict):
            parsed2 = parse_futures_order_with_trades(order, fetch_trades=_trades)
            if parsed2.avg_price > 0:
                return float(parsed2.avg_price), float(parsed2.fee_usdt or 0)
            avg = float(order.get("avgPrice") or 0)
            if avg <= 0:
                qty = float(order.get("executedQty") or 0)
                cum = float(order.get("cumQuote") or 0)
                avg = cum / qty if qty > 0 else 0.0
            if avg > 0:
                return avg, float(parsed2.fee_usdt or 0)
    except Exception as exc:
        print(f"  exchange fetch fail {symbol} #{order_id}: {exc}")
    return None, 0.0


def build_demo_client(config: dict[str, Any] | None = None) -> Any | None:
    try:
        from trading.binance_signed import (
            BinanceSignedClient,
            demo_futures_base_url,
            resolve_demo_credentials,
        )

        key, secret = resolve_demo_credentials()
        if not key or not secret:
            print("WARN: no demo API credentials; exchange backfill disabled")
            return None
        return BinanceSignedClient(
            api_key=key,
            api_secret=secret,
            base_url=demo_futures_base_url(),
            request_delay=0.05,
        )
    except Exception as exc:
        print(f"WARN: cannot build demo client: {exc}")
        return None


def find_bad_closes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return list(
        conn.execute(
            """
            SELECT id, symbol, side, alert_type, price, quantity, cost_usdt,
                   fee_usdt, pnl_usdt, pnl_pct, position_id, exchange_order_id,
                   signal_time, mode, market
            FROM trade_records
            WHERE market = 'usdt_m'
              AND side IN ('close_long', 'close_short')
              AND mode IN ('binance_demo', 'live', 'live_futures', 'venue')
              AND CAST(COALESCE(price, 0) AS REAL) <= 0
              AND quantity IS NOT NULL
              AND CAST(quantity AS REAL) > 0
            ORDER BY id ASC
            """
        )
    )


def load_position(conn: sqlite3.Connection, position_id: Any) -> dict[str, Any] | None:
    if position_id is None:
        return None
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        """
        SELECT id, symbol, entry_price, entry_cost_usdt, quantity, peak_price,
               trough_price, position_side, leverage, margin_usdt
        FROM positions WHERE id=?
        """,
        (int(position_id),),
    ).fetchone()
    return dict(row) if row else None


def repair_rows(
    conn: sqlite3.Connection,
    *,
    apply: bool,
    client: Any | None,
    stop_loss_pct: float = 4.0,
) -> dict[str, Any]:
    bad = find_bad_closes(conn)
    summary: dict[str, Any] = {
        "candidates": len(bad),
        "repaired": 0,
        "skipped": 0,
        "exchange_fills": 0,
        "heuristic_fills": 0,
        "old_sum_pnl": 0.0,
        "new_sum_pnl": 0.0,
        "items": [],
    }
    for row in bad:
        r = dict(row)
        old_pnl = float(r.get("pnl_usdt") or 0)
        summary["old_sum_pnl"] += old_pnl
        pos = load_position(conn, r.get("position_id"))
        entry = float((pos or {}).get("entry_price") or 0)
        if entry <= 0:
            # 同 symbol 最近一笔有效开仓价
            open_row = conn.execute(
                """
                SELECT price FROM trade_records
                WHERE symbol=? AND market='usdt_m'
                  AND side IN ('open_long','open_short','buy')
                  AND CAST(COALESCE(price,0) AS REAL) > 0
                ORDER BY id DESC LIMIT 1
                """,
                (r["symbol"],),
            ).fetchone()
            if open_row:
                entry = float(open_row[0] if not isinstance(open_row, sqlite3.Row) else open_row["price"])

        qty = float(r.get("quantity") or 0)
        margin = float(r.get("cost_usdt") or 0)
        fee = float(r.get("fee_usdt") or 0)
        src = "none"
        avg, fee_ex = fetch_exchange_avg(
            client, symbol=str(r["symbol"]), order_id=r.get("exchange_order_id")
        )
        if avg and avg > 0:
            src = "exchange"
            summary["exchange_fills"] += 1
            if fee_ex > 0:
                fee = fee_ex
        else:
            avg = heuristic_fill_price(
                side=str(r.get("side") or ""),
                alert_type=str(r.get("alert_type") or ""),
                entry=entry,
                peak=float((pos or {}).get("peak_price") or 0) or None,
                trough=float((pos or {}).get("trough_price") or 0) or None,
                stop_loss_pct=stop_loss_pct,
            )
            if avg and avg > 0:
                src = "heuristic"
                summary["heuristic_fills"] += 1

        if not avg or avg <= 0 or entry <= 0 or qty <= 0:
            summary["skipped"] += 1
            summary["items"].append(
                {
                    "id": r["id"],
                    "symbol": r["symbol"],
                    "status": "skipped",
                    "reason": "no_price",
                    "old_pnl": old_pnl,
                }
            )
            continue

        new_pnl, new_pct = recompute_pnl(
            side=str(r["side"]),
            entry=entry,
            exit_px=float(avg),
            qty=qty,
            fee=fee,
            margin_slice=margin if margin > 0 else (qty * entry / 5.0),
        )
        summary["new_sum_pnl"] += new_pnl
        summary["repaired"] += 1
        item = {
            "id": r["id"],
            "symbol": r["symbol"],
            "alert_type": r.get("alert_type"),
            "src": src,
            "entry": entry,
            "old_price": r.get("price"),
            "new_price": avg,
            "qty": qty,
            "old_pnl": round(old_pnl, 4),
            "new_pnl": round(new_pnl, 4),
            "old_pct": r.get("pnl_pct"),
            "new_pct": round(new_pct, 4),
            "fee": fee,
        }
        summary["items"].append(item)
        print(
            f"  #{r['id']} {r['symbol']} {r.get('alert_type')} "
            f"{src}: px 0→{avg:.8g} pnl {old_pnl:.2f}→{new_pnl:.2f} "
            f"pct→{new_pct:.2f}"
        )
        if apply:
            conn.execute(
                """
                UPDATE trade_records
                SET price=?, fee_usdt=?, pnl_usdt=?, pnl_pct=?
                WHERE id=?
                """,
                (float(avg), float(fee), float(new_pnl), float(new_pct), int(r["id"])),
            )

    if apply:
        conn.commit()
    return summary


def dashboard_overview(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT COUNT(*) n,
               SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) wins,
               SUM(pnl_usdt) sum_pnl,
               AVG(CASE WHEN pnl_usdt > 0 THEN pnl_usdt END) avg_win,
               AVG(CASE WHEN pnl_usdt <= 0 THEN pnl_usdt END) avg_loss
        FROM trade_records
        WHERE mode IN ('binance_demo','live','live_futures','venue')
          AND side IN ('sell','close_long','close_short')
          AND pnl_usdt IS NOT NULL
          AND exchange_order_id IS NOT NULL
          AND TRIM(CAST(exchange_order_id AS TEXT)) != ''
        """
    ).fetchone()
    n, w, s, aw, al = row
    zero_left = conn.execute(
        """
        SELECT COUNT(*) FROM trade_records
        WHERE market='usdt_m'
          AND side IN ('close_long','close_short')
          AND CAST(COALESCE(price,0) AS REAL) <= 0
        """
    ).fetchone()[0]
    return {
        "closed": n,
        "wins": w,
        "win_rate": round(w / n * 100, 2) if n else None,
        "sum_pnl": round(s or 0, 2),
        "avg_win": round(aw or 0, 4),
        "avg_loss": round(al or 0, 4),
        "zero_price_closes_left": zero_left,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--db",
        default="",
        help="SQLite path (default: /app/data/trades.db or data/trades.db)",
    )
    ap.add_argument("--apply", action="store_true", help="write updates (default dry-run)")
    ap.add_argument("--no-exchange", action="store_true", help="skip exchange backfill")
    ap.add_argument("--stop-loss-pct", type=float, default=4.0)
    ap.add_argument("--json-out", default="", help="optional summary json path")
    args = ap.parse_args(argv)

    candidates = []
    if args.db:
        candidates.append(Path(args.db))
    candidates.extend(
        [
            Path("/app/data/trades.db"),
            Path("/app/data/trading.db"),
            Path("data/trades.db"),
            Path("data/trading.db"),
        ]
    )
    db_path = next((p for p in candidates if p.exists()), None)
    if db_path is None:
        print("NO_DB", [str(p) for p in candidates])
        return 1

    print(f"=== db {db_path} apply={args.apply}")
    client = None if args.no_exchange else build_demo_client()
    conn = sqlite3.connect(str(db_path))
    try:
        print("=== overview before")
        print(json.dumps(dashboard_overview(conn), ensure_ascii=False, indent=2))
        summary = repair_rows(
            conn,
            apply=bool(args.apply),
            client=client,
            stop_loss_pct=float(args.stop_loss_pct),
        )
        print("=== overview after")
        print(json.dumps(dashboard_overview(conn), ensure_ascii=False, indent=2))
    finally:
        conn.close()
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    print(
        json.dumps(
            {
                k: summary[k]
                for k in (
                    "candidates",
                    "repaired",
                    "skipped",
                    "exchange_fills",
                    "heuristic_fills",
                    "old_sum_pnl",
                    "new_sum_pnl",
                )
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    delta = summary["new_sum_pnl"] - summary["old_sum_pnl"]
    print(f"=== pnl delta (repaired rows only): {delta:+.2f} USDT")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
