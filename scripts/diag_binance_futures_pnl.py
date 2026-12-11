#!/usr/bin/env python3
"""Analyze whether Binance USDT-M futures is profitable (VPS / container)."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

for p in (Path("/app"), Path(__file__).resolve().parents[1], Path.cwd()):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _f(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def main() -> int:
    db_path = Path("/app/data/trades.db")
    if not db_path.exists():
        db_path = Path("data/trades.db")
    print("=== db", db_path)
    if not db_path.exists():
        print("NO_DB")
        return 1

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    print("=== futures trade counts by exchange/mode/side ===")
    for r in conn.execute(
        """
        SELECT LOWER(COALESCE(exchange,'binance')) AS exchange,
               mode, side, COUNT(*) n,
               ROUND(SUM(COALESCE(pnl_usdt,0)), 2) sum_pnl,
               ROUND(SUM(COALESCE(fee_usdt,0)), 2) sum_fee,
               ROUND(SUM(COALESCE(cost_usdt,0)), 2) sum_cost
        FROM trade_records
        WHERE LOWER(COALESCE(market,''))='usdt_m'
        GROUP BY 1,2,3
        ORDER BY exchange, mode, side
        """
    ):
        print(dict(r))

    print("=== binance futures closed PnL (close_long/close_short with pnl) ===")
    closed = conn.execute(
        """
        SELECT COUNT(*) n,
               SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) wins,
               SUM(CASE WHEN pnl_usdt IS NOT NULL AND pnl_usdt <= 0 THEN 1 ELSE 0 END) losses,
               SUM(CASE WHEN pnl_usdt IS NULL THEN 1 ELSE 0 END) null_pnl,
               ROUND(SUM(COALESCE(pnl_usdt,0)), 2) total_pnl,
               ROUND(AVG(pnl_usdt), 4) avg_pnl,
               ROUND(AVG(pnl_pct), 4) avg_pnl_pct,
               ROUND(SUM(COALESCE(fee_usdt,0)), 2) total_fee,
               MIN(signal_time) first_t,
               MAX(signal_time) last_t
        FROM trade_records
        WHERE LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
          AND side IN ('close_long','close_short')
        """
    ).fetchone()
    print(dict(closed))

    n = int(closed["n"] or 0)
    wins = int(closed["wins"] or 0)
    losses = int(closed["losses"] or 0)
    decided = wins + losses
    wr = (wins / decided * 100.0) if decided else 0.0
    print(
        f"  win_rate={wr:.1f}% ({wins}W/{losses}L) "
        f"total_pnl={closed['total_pnl']} fee={closed['total_fee']}"
    )

    print("=== PnL by alert_type (closes) ===")
    for r in conn.execute(
        """
        SELECT COALESCE(alert_type,'?') alert_type,
               COUNT(*) n,
               SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) wins,
               ROUND(SUM(COALESCE(pnl_usdt,0)), 2) total_pnl,
               ROUND(AVG(pnl_pct), 4) avg_pnl_pct
        FROM trade_records
        WHERE LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
          AND side IN ('close_long','close_short')
        GROUP BY 1
        ORDER BY total_pnl ASC
        """
    ):
        print(dict(r))

    print("=== top 10 winners / losers by symbol (closed) ===")
    by_sym = conn.execute(
        """
        SELECT symbol,
               COUNT(*) n,
               SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) wins,
               ROUND(SUM(COALESCE(pnl_usdt,0)), 2) total_pnl,
               ROUND(AVG(pnl_pct), 4) avg_pnl_pct
        FROM trade_records
        WHERE LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
          AND side IN ('close_long','close_short')
          AND pnl_usdt IS NOT NULL
        GROUP BY symbol
        ORDER BY total_pnl DESC
        """
    ).fetchall()
    print("  winners:")
    for r in by_sym[:10]:
        if _f(r["total_pnl"]) > 0:
            print(" ", dict(r))
    print("  losers:")
    losers = [r for r in by_sym if _f(r["total_pnl"]) < 0]
    for r in sorted(losers, key=lambda x: _f(x["total_pnl"]))[:10]:
        print(" ", dict(r))

    print("=== daily closed PnL (Shanghai date, last 14 days) ===")
    for r in conn.execute(
        """
        SELECT date(signal_time, '+8 hours') AS day_sh,
               COUNT(*) n,
               SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) wins,
               ROUND(SUM(COALESCE(pnl_usdt,0)), 2) total_pnl
        FROM trade_records
        WHERE LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
          AND side IN ('close_long','close_short')
        GROUP BY 1
        ORDER BY 1 DESC
        LIMIT 14
        """
    ):
        print(dict(r))

    print("=== open futures positions (local mirror) ===")
    opens = conn.execute(
        """
        SELECT COUNT(*) n,
               ROUND(SUM(COALESCE(entry_cost_usdt, margin_usdt, 0)), 2) margin_sum
        FROM positions
        WHERE status='open'
          AND LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
        """
    ).fetchone()
    print(dict(opens))
    for r in conn.execute(
        """
        SELECT id, symbol, position_side, entry_price, quantity,
               entry_cost_usdt, margin_usdt, leverage, entry_time
        FROM positions
        WHERE status='open'
          AND LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
        ORDER BY id DESC
        LIMIT 15
        """
    ):
        print(dict(r))

    print("=== recent 12 futures closes ===")
    for r in conn.execute(
        """
        SELECT id, signal_time, symbol, side, alert_type, price, quantity,
               cost_usdt, pnl_usdt, pnl_pct, fee_usdt, exchange_order_id
        FROM trade_records
        WHERE LOWER(COALESCE(market,''))='usdt_m'
          AND LOWER(COALESCE(exchange,'binance'))='binance'
          AND side IN ('close_long','close_short')
        ORDER BY id DESC
        LIMIT 12
        """
    ):
        print(dict(r))

    # Live exchange view
    print("=== exchange futures wallet / unrealized ===")
    try:
        import yaml
        from trading.live_futures import LiveFuturesExecutor

        cfg_path = Path("/app/config.yaml")
        if not cfg_path.exists():
            cfg_path = Path("config.yaml")
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        fut = LiveFuturesExecutor(cfg)
        print(
            json.dumps(
                {
                    "enabled": fut.enabled,
                    "mode": getattr(fut, "mode", None),
                    "wallet_available": fut.get_wallet_balance(),
                    "wallet_equity": fut.get_wallet_equity(),
                },
                ensure_ascii=False,
            )
        )
        risk = fut.client.request("GET", "/fapi/v2/positionRisk", signed=True)
        live = [r for r in (risk or []) if abs(_f(r.get("positionAmt"))) > 0]
        print(f"  exchange_open={len(live)}")
        upl = 0.0
        for r in live:
            u = _f(r.get("unRealizedProfit"))
            upl += u
            print(
                " ",
                {
                    "symbol": r.get("symbol"),
                    "side": r.get("positionSide"),
                    "amt": r.get("positionAmt"),
                    "entry": r.get("entryPrice"),
                    "mark": r.get("markPrice"),
                    "upl": round(u, 4),
                    "lev": r.get("leverage"),
                },
            )
        print(f"  unrealized_pnl_sum={round(upl, 2)}")
        # income history if available
        try:
            income = fut.client.request(
                "GET",
                "/fapi/v1/income",
                signed=True,
                params={"incomeType": "REALIZED_PNL", "limit": 100},
            )
            rows = income if isinstance(income, list) else []
            total_inc = sum(_f(x.get("income")) for x in rows)
            print(
                f"  income REALIZED_PNL last_{len(rows)}="
                f"{round(total_inc, 2)}"
            )
            by_day: dict[str, float] = defaultdict(float)
            for x in rows:
                ts = int(x.get("time") or 0)
                # Shanghai date from ms
                from datetime import datetime, timedelta, timezone

                if ts:
                    dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc) + timedelta(
                        hours=8
                    )
                    by_day[dt.strftime("%Y-%m-%d")] += _f(x.get("income"))
            print("  income by day (SH, from last page):")
            for d in sorted(by_day.keys(), reverse=True)[:10]:
                print(f"    {d}: {round(by_day[d], 2)}")
        except Exception as exc:
            print(f"  income fetch skipped: {exc}")
    except Exception as exc:
        print(f"  exchange probe failed: {exc}")

    print("=== VERDICT ===")
    total = _f(closed["total_pnl"])
    if n == 0:
        print("  NO closed binance futures trades with pnl in DB")
    elif total > 0:
        print(f"  PROFITABLE on closed trades: +{total} USDT, WR {wr:.1f}%")
    elif total < 0:
        print(f"  LOSING on closed trades: {total} USDT, WR {wr:.1f}%")
    else:
        print(f"  FLAT on closed trades: 0 USDT, WR {wr:.1f}%")
    print("=== done ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
