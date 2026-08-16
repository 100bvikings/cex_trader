"""回测 CLI 入口。"""

from __future__ import annotations

import argparse
import copy
import itertools
import sys
from pathlib import Path

# 确保项目根在 path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.runner import run_backtest_cli
from core.config import get_nested, load_config


def cmd_run(args: argparse.Namespace) -> None:
    report = run_backtest_cli(
        args.symbol,
        args.start,
        args.end,
        market=args.market,
        config_path=args.config,
        aggressive=args.aggressive,
    )
    mode = "妖币模式" if args.aggressive else "标准模式"
    print(f"\n[{mode}]")
    print(report.format_text())
    print(f"\nReport saved: data/backtest_reports/{report.run_id}_{report.symbol}.txt")


def cmd_sweep(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    sweep_cfg = config.get("backtest", {}).get("sweep", {})
    grid = sweep_cfg.get("param_grid", {})
    if not grid:
        print("No param_grid configured")
        return

    keys = list(grid.keys())
    values = [grid[k] for k in keys]
    optimize = sweep_cfg.get("optimize_for", "win_rate")
    best_score = -1e18
    best_params: dict = {}
    best_report = None

    for combo in itertools.product(*values):
        cfg = copy.deepcopy(config)
        for k, v in zip(keys, combo):
            parts = k.split(".")
            node = cfg
            for p in parts[:-1]:
                node = node.setdefault(p, {})
            node[parts[-1]] = v

        from backtest.runner import BacktestRunner
        from backtest.data_loader import load_candles
        from binance.rest_client import BinanceRestClient
        from datetime import datetime, timezone

        bcfg = cfg.get("binance", {})
        client = BinanceRestClient(
            bcfg.get("spot_base_url", "https://api.binance.com"),
            bcfg.get("futures_base_url", "https://fapi.binance.com"),
        )
        start_dt = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
        end_dt = datetime.fromisoformat(args.end).replace(tzinfo=timezone.utc)
        interval = cfg.get("backtest", {}).get("default_interval", "5m")
        candles = load_candles(client, args.symbol, interval, start_dt, end_dt, market=args.market)
        client.close()

        runner = BacktestRunner(cfg)
        report = runner.run(args.symbol, candles, market=args.market, start=start_dt, end=end_dt)

        if optimize == "total_pnl":
            metric = report.final_balance - report.initial_balance
        elif optimize == "win_rate":
            metric = report.win_rate
        else:
            metric = report.total_return_pct

        params = dict(zip(keys, combo))
        print(f"{params} → {optimize}={metric:.2f} alerts={len(report.alerts)} trades={len(report.trades)}")

        if metric > best_score:
            best_score = metric
            best_params = params
            best_report = report

    print("\n=== Best ===")
    print(best_params)
    if best_report:
        print(best_report.format_text())


def main() -> None:
    parser = argparse.ArgumentParser(description="Binance pump monitor backtest")
    parser.add_argument("-c", "--config", default=str(ROOT / "config.yaml"))
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Run single backtest")
    run_p.add_argument("--symbol", required=True)
    run_p.add_argument("--market", default="spot", choices=["spot", "usdt_m"])
    run_p.add_argument("--start", required=True, help="YYYY-MM-DD")
    run_p.add_argument("--end", required=True, help="YYYY-MM-DD")
    run_p.add_argument("--aggressive", action="store_true", help="妖币激进模式")
    run_p.set_defaults(func=cmd_run)

    sweep_p = sub.add_parser("sweep", help="Parameter sweep")
    sweep_p.add_argument("--symbol", required=True)
    sweep_p.add_argument("--market", default="spot")
    sweep_p.add_argument("--start", required=True)
    sweep_p.add_argument("--end", required=True)
    sweep_p.set_defaults(func=cmd_sweep)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
