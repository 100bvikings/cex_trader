#!/usr/bin/env python3
"""VPS 诊断：最近告警、开仓、多空与亏损来源。"""

from __future__ import annotations

import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DBS = [Path("/app/data/trades.db"), Path("data/trades.db")]
LOOKBACK_DAYS = 14


def main() -> None:
    db = next((p for p in DBS if p.exists()), None)
    print("=== db", db)
    if not db:
        raise SystemExit("NO_DB")
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    since = (datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)).isoformat()
    print("=== since", since)

    print("=== alerts by type/level")
    for r in conn.execute(
        """
        SELECT alert_type, alert_level, COUNT(*) n,
               SUM(CASE WHEN trade_order_no IS NOT NULL AND trade_order_no != '' THEN 1 ELSE 0 END) traded
        FROM alert_log
        WHERE signal_time >= ?
        GROUP BY alert_type, alert_level
        ORDER BY n DESC
        """,
        (since,),
    ):
        print(f"  {r['alert_type']} {r['alert_level']} n={r['n']} traded={r['traded']}")

    print("=== alerts by day")
    for r in conn.execute(
        """
        SELECT substr(signal_time, 1, 10) d, alert_type, COUNT(*) n
        FROM alert_log
        WHERE signal_time >= ?
        GROUP BY d, alert_type
        ORDER BY d, n DESC
        """,
        (since,),
    ):
        print(f"  {r['d']} {r['alert_type']} {r['n']}")

    print("=== trade sides")
    for r in conn.execute(
        """
        SELECT side, alert_type, COUNT(*) n,
               ROUND(SUM(COALESCE(pnl_usdt,0)), 2) pnl
        FROM trade_records
        WHERE signal_time >= ? AND market = 'usdt_m'
        GROUP BY side, alert_type
        ORDER BY side, n DESC
        """,
        (since,),
    ):
        print(f"  {r['side']} {r['alert_type']} n={r['n']} pnl={r['pnl']}")

    print("=== closed positions")
    rows = conn.execute(
        """
        SELECT id, symbol, position_side, entry_time, exit_time, entry_price, quantity
        FROM positions
        WHERE market = 'usdt_m' AND status != 'open' AND exit_time >= ?
        ORDER BY exit_time
        """,
        (since,),
    ).fetchall()
    print("  closed", len(rows))

    opens = {
        int(r["position_id"]): r
        for r in conn.execute(
            """
            SELECT position_id, alert_type, score, side, signal_time, price
            FROM trade_records
            WHERE market = 'usdt_m' AND side IN ('open_long','open_short','buy')
            """
        )
        if r["position_id"] is not None
    }
    closes = defaultdict(list)
    for r in conn.execute(
        """
        SELECT position_id, alert_type, pnl_usdt, pnl_pct, signal_time, side
        FROM trade_records
        WHERE market = 'usdt_m' AND side IN ('close_long','close_short','sell')
        """
    ):
        if r["position_id"] is not None:
            closes[int(r["position_id"])].append(r)

    by_side = defaultdict(lambda: [0, 0, 0.0])
    by_open = defaultdict(lambda: [0, 0, 0.0])
    by_day = defaultdict(lambda: [0, 0, 0.0])
    trips = []
    for p in rows:
        pid = int(p["id"])
        pnl = sum(float(c["pnl_usdt"] or 0) for c in closes.get(pid, []))
        op = opens.get(pid)
        open_type = op["alert_type"] if op else "?"
        side = p["position_side"] or ("SHORT" if op and op["side"] == "open_short" else "LONG")
        win = 1 if pnl > 0 else 0
        by_side[side][0] += 1
        by_side[side][1] += win
        by_side[side][2] += pnl
        by_open[f"{side}:{open_type}"][0] += 1
        by_open[f"{side}:{open_type}"][1] += win
        by_open[f"{side}:{open_type}"][2] += pnl
        day = str(p["exit_time"] or "")[:10]
        by_day[day][0] += 1
        by_day[day][1] += win
        by_day[day][2] += pnl
        trips.append((pnl, p["exit_time"], p["symbol"], side, open_type, closes.get(pid, [{}])[-1]["alert_type"] if closes.get(pid) else "?"))

    print("=== closed by side")
    for side, (n, w, pnl) in sorted(by_side.items()):
        wr = (100.0 * w / n) if n else 0
        print(f"  {side} n={n} wr={wr:.1f}% pnl={pnl:.2f}")
    print("=== closed by open type")
    for k, (n, w, pnl) in sorted(by_open.items(), key=lambda kv: kv[1][2]):
        wr = (100.0 * w / n) if n else 0
        print(f"  {k} n={n} wr={wr:.1f}% pnl={pnl:.2f}")
    print("=== closed by exit day")
    for d, (n, w, pnl) in sorted(by_day.items()):
        wr = (100.0 * w / n) if n else 0
        print(f"  {d} n={n} wr={wr:.1f}% pnl={pnl:.2f}")
    print("=== worst 20")
    for pnl, et, sym, side, ot, ct in sorted(trips)[:20]:
        print(f"  {et} {sym} {side} {pnl:.2f} open={ot} close={ct}")
    print("=== best 10")
    for pnl, et, sym, side, ot, ct in sorted(trips, reverse=True)[:10]:
        print(f"  {et} {sym} {side} {pnl:.2f} open={ot} close={ct}")

    print("=== open positions")
    for r in conn.execute(
        """
        SELECT id, symbol, position_side, entry_time, entry_price, quantity, entry_cost_usdt
        FROM positions
        WHERE market = 'usdt_m' AND status = 'open'
        ORDER BY id
        """
    ):
        op = opens.get(int(r["id"]))
        print(
            f"  #{r['id']} {r['symbol']} {r['position_side']} entry={r['entry_time']} "
            f"px={r['entry_price']} cost={r['entry_cost_usdt']} open={op['alert_type'] if op else '?'}"
        )

    print("=== strategy open_skip reasons")
    try:
        for r in conn.execute(
            """
            SELECT side, reason, COUNT(*) n
            FROM strategy_events
            WHERE event_time >= ? AND event_type = 'open_skip'
            GROUP BY side, reason
            ORDER BY n DESC
            LIMIT 40
            """,
            (since,),
        ):
            print(f"  {r['side']} n={r['n']} {r['reason']}")
    except Exception as exc:
        print("  strategy_events failed", exc)

    print("=== closes since 2026-12-24")
    for pnl, et, sym, side, ot, ct in sorted(trips, key=lambda x: str(x[1])):
        if str(et) >= "2026-12-24":
            print(f"  {et} {sym} {side} {pnl:.2f} open={ot} close={ct}")

    print("=== live long trigger config")
    try:
        from core.config_manager import ConfigManager

        cfg_path = Path("/app/config.yaml") if Path("/app/config.yaml").exists() else Path("config.yaml")
        cfg = ConfigManager(cfg_path).get_effective()
        long_trig = (
            ((cfg.get("trading") or {}).get("futures_paper") or {})
            .get("open_triggers", {})
            .get("long", {})
        )
        short_trig = (
            ((cfg.get("trading") or {}).get("futures_paper") or {})
            .get("open_triggers", {})
            .get("short", {})
        )
        print("  aggressive", (cfg.get("aggressive_mode") or {}).get("enabled"))
        print("  long", long_trig.get("modes"), "min_score", long_trig.get("min_score"), "levels", long_trig.get("alert_levels"))
        print("  short", short_trig.get("modes"), "min_score", short_trig.get("min_score"))
        print("  mtf", (cfg.get("trading") or {}).get("mtf"))
    except Exception as exc:
        print("  config load failed", exc)
    for cfg_path in (
        Path("/app/data/config_overrides.yaml"),
        Path("data/config_overrides.yaml"),
    ):
        print("  overrides", cfg_path, cfg_path.exists())
        if cfg_path.exists():
            print(cfg_path.read_text(errors="replace")[:1500])

    print("=== recent A/S pump alerts")
    for r in conn.execute(
        """
        SELECT id, signal_time, symbol, alert_level, score, trade_order_no, signal_source
        FROM alert_log
        WHERE signal_time >= ? AND alert_type = 'PUMP_USDT_M' AND alert_level IN ('A','S')
        ORDER BY id DESC
        LIMIT 30
        """,
        (since,),
    ):
        print(
            f"  #{r['id']} {r['signal_time']} {r['symbol']} {r['alert_level']} "
            f"score={r['score']} trade={r['trade_order_no']} src={r['signal_source']}"
        )


if __name__ == "__main__":
    main()
