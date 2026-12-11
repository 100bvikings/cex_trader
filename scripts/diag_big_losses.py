"""VPS one-shot: reconstruct worst futures/spot round-trips."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SYMBOLS = [
    "SKYAIUSDT",
    "POWERUSDT",
    "TRADOORUSDT",
    "MUSDT",
    "ICNTUSDT",
    "TAGUSDT",
    "GUSDT",
    "SQDUSDT",
    "1000CHEEMSUSDT",
    "GRIFFAINUSDT",
    "MOVRUSDT",
    "THEUSDT",
]

candidates = [
    Path("/app/data/trades.db"),
    Path("/app/data/trading.db"),
    Path("data/trades.db"),
    Path("data/trading.db"),
]
db_path = next((p for p in candidates if p.exists()), None)
if db_path is None:
    raise SystemExit(f"NO_DB {[str(p) for p in candidates]}")
print("=== db", db_path)

conn = sqlite3.connect(str(db_path))
conn.row_factory = sqlite3.Row


def rows(sql: str, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


# Schema peek
print("=== trade_records columns")
print([r["name"] for r in rows("PRAGMA table_info(trade_records)")])
print("=== positions columns")
print([r["name"] for r in rows("PRAGMA table_info(positions)")])

# Spot worst 10
print("\n=== SPOT worst 10 closes")
for r in rows(
    """
    SELECT id, symbol, side, alert_type, price, quantity, cost_usdt, fee_usdt,
           pnl_usdt, pnl_pct, position_id, signal_time, exchange_order_id, score
    FROM trade_records
    WHERE mode IN ('binance_demo','live','venue')
      AND market='spot'
      AND side='sell'
      AND pnl_usdt IS NOT NULL
      AND exchange_order_id IS NOT NULL
      AND TRIM(CAST(exchange_order_id AS TEXT)) != ''
    ORDER BY pnl_usdt ASC LIMIT 10
    """
):
    print(
        f"  {r['signal_time']} {r['symbol']} {r['alert_type']} "
        f"px={r['price']} qty={r['quantity']} cost={r['cost_usdt']} "
        f"pnl={r['pnl_usdt']:.2f} pct={r['pnl_pct']} fee={r['fee_usdt']} "
        f"pos={r['position_id']} score={r['score']}"
    )

# Futures worst 15 already known; deep dive each symbol
for sym in SYMBOLS:
    print(f"\n======== {sym} ========")
    trades = rows(
        """
        SELECT id, mode, market, side, alert_type, alert_level, score,
               price, quantity, cost_usdt, fee_usdt, pnl_usdt, pnl_pct,
               position_id, signal_time, exchange_order_id, client_order_id,
               score_breakdown, run_id, exchange
        FROM trade_records
        WHERE symbol=?
          AND mode IN ('binance_demo','live','live_futures','venue')
          AND exchange_order_id IS NOT NULL
          AND TRIM(CAST(exchange_order_id AS TEXT)) != ''
        ORDER BY signal_time ASC, id ASC
        """,
        (sym,),
    )
    print(f" trades={len(trades)}")
    for t in trades:
        sb = t.get("score_breakdown")
        if isinstance(sb, str) and len(sb) > 180:
            sb = sb[:180] + "..."
        price_move = None
        print(
            f"  #{t['id']} {t['signal_time']} {t['market']} {t['side']} "
            f"{t['alert_type']}/{t['alert_level']} score={t['score']} "
            f"px={t['price']} qty={t['quantity']} cost={t['cost_usdt']} "
            f"fee={t['fee_usdt']} pnl_u={t['pnl_usdt']} pnl%={t['pnl_pct']} "
            f"pos={t['position_id']} oid={t['exchange_order_id']}"
        )
        if sb:
            print(f"     breakdown={sb}")

    # Group by position_id
    by_pos: dict = {}
    for t in trades:
        pid = t.get("position_id")
        by_pos.setdefault(pid, []).append(t)
    for pid, ts in by_pos.items():
        opens = [x for x in ts if x["side"] in ("buy", "open_long", "open_short")]
        closes = [x for x in ts if x["side"] in ("sell", "close_long", "close_short")]
        if not opens and not closes:
            continue
        print(f"  -- position_id={pid} opens={len(opens)} closes={len(closes)}")
        if opens:
            o = opens[0]
            entry = float(o["price"] or 0)
            oqty = float(o["quantity"] or 0)
            omargin = float(o["cost_usdt"] or 0)
            lev = (oqty * entry / omargin) if omargin > 0 and entry > 0 else None
            print(
                f"     open px={entry} qty={oqty} margin/cost={omargin} "
                f"implied_lev={round(lev,2) if lev else None} "
                f"type={o['alert_type']} score={o['score']}"
            )
        sum_close_pnl = sum(float(c["pnl_usdt"] or 0) for c in closes)
        sum_close_qty = sum(float(c["quantity"] or 0) for c in closes)
        print(f"     closes sum_pnl={round(sum_close_pnl,2)} sum_qty={sum_close_qty}")
        for c in closes:
            entry = float(opens[0]["price"]) if opens else None
            exit_px = float(c["price"] or 0)
            qty = float(c["quantity"] or 0)
            if entry and entry > 0 and qty > 0:
                # LONG price move
                price_pnl_pct = (exit_px - entry) / entry * 100
                gross = (exit_px - entry) * qty
                notional = entry * qty
                print(
                    f"     close#{c['id']} {c['alert_type']} exit={exit_px} qty={qty} "
                    f"price_move%={round(price_pnl_pct,2)} gross≈{round(gross,2)} "
                    f"notional≈{round(notional,2)} "
                    f"recorded_pnl={c['pnl_usdt']} recorded%={c['pnl_pct']} "
                    f"cost/margin_slice={c['cost_usdt']}"
                )
            else:
                print(
                    f"     close#{c['id']} {c['alert_type']} exit={exit_px} qty={qty} "
                    f"recorded_pnl={c['pnl_usdt']} recorded%={c['pnl_pct']}"
                )

    # positions table history if any
    try:
        poss = rows(
            """
            SELECT id, symbol, market, status, entry_price, entry_cost_usdt, quantity,
                   peak_price, trough_price, entry_time, exit_time, position_side,
                   leverage, margin_type, margin_usdt, liquidation_price,
                   open_fee_usdt, exchange_order_id, exchange
            FROM positions WHERE symbol=? ORDER BY id
            """,
            (sym,),
        )
        print(f"  positions rows={len(poss)}")
        for p in poss:
            print("   ", json.dumps(p, ensure_ascii=False, default=str))
    except Exception as exc:
        print("  positions query failed:", exc)

# Summary: futures closes where |price move| from paired open contradicts stop
print("\n=== FUTURES closes with |margin pnl%| > 100 (blown past 5x)")
for r in rows(
    """
    SELECT symbol, alert_type, price, quantity, cost_usdt, pnl_usdt, pnl_pct,
           position_id, signal_time
    FROM trade_records
    WHERE mode IN ('binance_demo','live','live_futures','venue')
      AND market='usdt_m'
      AND side IN ('close_long','close_short')
      AND pnl_usdt IS NOT NULL
      AND ABS(COALESCE(pnl_pct,0)) > 100
      AND exchange_order_id IS NOT NULL
    ORDER BY pnl_usdt ASC
    """
):
    print(
        f"  {r['signal_time']} {r['symbol']} {r['alert_type']} "
        f"pnl={r['pnl_usdt']:.2f} pct={r['pnl_pct']} margin_slice={r['cost_usdt']} "
        f"px={r['price']} qty={r['quantity']} pos={r['position_id']}"
    )

# Alert log around big losers
print("\n=== alert_log for top loser symbols (last 40 each max)")
for sym in SYMBOLS[:6]:
    al = rows(
        """
        SELECT signal_time, alert_type, alert_level, score, price, message
        FROM alert_log WHERE symbol=? ORDER BY id DESC LIMIT 12
        """,
        (sym,),
    )
    print(f" -- {sym} alerts={len(al)}")
    for a in reversed(al):
        msg = (a.get("message") or "")[:100]
        print(
            f"   {a['signal_time']} {a['alert_type']}/{a['alert_level']} "
            f"score={a['score']} px={a['price']} {msg}"
        )

print("\n=== done")
