"""分析 CLI。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.db import Database
from core.config import load_config


def cmd_summary(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    db = Database(config.get("analysis", {}).get("db_path", "data/trades.db"))
    with db.session() as conn:
        cur = conn.execute(
            """SELECT COUNT(*) as n FROM trade_records WHERE mode=? AND side='buy'""",
            (args.mode,),
        )
        buys = cur.fetchone()["n"]
        cur = conn.execute(
            """SELECT COUNT(*) as n, AVG(pnl_pct) as avg_pnl,
                      SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) as wins
               FROM trade_records WHERE mode=? AND side='sell'""",
            (args.mode,),
        )
        row = cur.fetchone()
        sells = row["n"]
        wins = row["wins"] or 0
        avg_pnl = row["avg_pnl"] or 0
        win_rate = wins / sells * 100 if sells else 0

        cur = conn.execute(
            """SELECT balance_usdt FROM account_snapshots
               ORDER BY id DESC LIMIT 1"""
        )
        bal_row = cur.fetchone()
        balance = bal_row["balance_usdt"] if bal_row else 0

    print(f"Mode: {args.mode}")
    print(f"Buys: {buys} | Sells: {sells} | Win rate: {win_rate:.1f}%")
    print(f"Avg PnL per sell: {avg_pnl:+.2f}%")
    print(f"Latest balance: {balance:,.2f} USDT")


def cmd_trades(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    db = Database(config.get("analysis", {}).get("db_path", "data/trades.db"))
    with db.session() as conn:
        cur = conn.execute(
            """SELECT * FROM trade_records WHERE symbol=? ORDER BY id""",
            (args.symbol,),
        )
        rows = cur.fetchall()
    for r in rows:
        pnl = f" pnl={r['pnl_pct']:+.1f}%" if r["pnl_pct"] is not None else ""
        print(
            f"{r['signal_time']} {r['side']} {r['symbol']} @ {r['price']:.6g} "
            f"${r['cost_usdt']:.0f}{pnl} [{r['alert_type']}]"
        )


def cmd_balance_curve(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    db = Database(config.get("analysis", {}).get("db_path", "data/trades.db"))
    with db.session() as conn:
        cur = conn.execute(
            "SELECT timestamp, balance_usdt, event FROM account_snapshots ORDER BY id"
        )
        rows = cur.fetchall()
    for r in rows:
        print(f"{r['timestamp']} {r['event']:4s} {r['balance_usdt']:,.2f} USDT")


def main() -> None:
    parser = argparse.ArgumentParser(description="Trade analysis")
    parser.add_argument("-c", "--config", default=str(ROOT / "config.yaml"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("summary")
    s.add_argument("--mode", default="paper")
    s.set_defaults(func=cmd_summary)

    t = sub.add_parser("trades")
    t.add_argument("--symbol", required=True)
    t.set_defaults(func=cmd_trades)

    b = sub.add_parser("balance_curve")
    b.set_defaults(func=cmd_balance_curve)

    ac = sub.add_parser("alert_conversion")
    ac.add_argument("--run-id", default=None)
    ac.set_defaults(func=cmd_alert_conversion)

    args = parser.parse_args()
    args.func(args)


def cmd_alert_conversion(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    db = Database(config.get("analysis", {}).get("db_path", "data/trades.db"))
    with db.session() as conn:
        if args.run_id:
            alerts = conn.execute(
                "SELECT alert_level, COUNT(*) as n FROM alert_log WHERE run_id=? GROUP BY alert_level",
                (args.run_id,),
            ).fetchall()
            trades = conn.execute(
                "SELECT COUNT(*) as n FROM trade_records WHERE side='buy' AND run_id=?",
                (args.run_id,),
            ).fetchone()
        else:
            alerts = conn.execute(
                "SELECT alert_level, COUNT(*) as n FROM alert_log GROUP BY alert_level"
            ).fetchall()
            trades = conn.execute(
                "SELECT COUNT(*) as n FROM trade_records WHERE side='buy'"
            ).fetchone()
    total_alerts = sum(r["n"] for r in alerts)
    buys = trades["n"] if trades else 0
    print(f"Alerts total: {total_alerts}")
    for r in alerts:
        print(f"  {r['alert_level']}: {r['n']}")
    rate = buys / total_alerts * 100 if total_alerts else 0
    print(f"Buy conversion: {buys}/{total_alerts} = {rate:.1f}%")


if __name__ == "__main__":
    main()
