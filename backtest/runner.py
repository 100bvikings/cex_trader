"""回测主循环。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from analysis.db import Database
from backtest.data_loader import ms_to_datetime, parse_interval_minutes
from backtest.report import BacktestReport
from binance.rest_client import BinanceRestClient
from core.aggressive import apply_aggressive_mode
from core.alert_manager import AlertManager
from core.config import load_config
from core.models import AlertLevel, AlertSignal, Candle, Market
from core.pump_detector import compute_pump_metrics, has_pump_trigger
from core.scoring.engine import ScoringEngine
from core.sell_detector import SellDetector
from trading.models import TradeSignal
from trading.paper import PaperTradingExecutor


class BacktestRunner:
    MIN_HISTORY = 72

    def __init__(self, config: dict[str, Any] | None = None, *, aggressive: bool = False) -> None:
        raw = config or load_config()
        if aggressive:
            raw = apply_aggressive_mode({**raw, "aggressive_mode": {**raw.get("aggressive_mode", {}), "enabled": True}})
        self.config = raw
        self.aggressive = aggressive or raw.get("aggressive_mode", {}).get("enabled", False)
        self.db = Database(self.config.get("runtime", {}).get("db_path", "data/trades.db"))
        self.scoring = ScoringEngine(self.config)
        self.scoring.set_pump_config(self.config.get("pump", {}))
        self.sell_detector = SellDetector(self.config, self.scoring, aggressive=self.aggressive)
        self.alert_manager = AlertManager(self.config, self.db, persist_cooldown=False)

    def run(
        self,
        symbol: str,
        candles: list[Candle],
        *,
        market: str = "spot",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> BacktestReport:
        run_id = uuid.uuid4().hex[:12]
        interval = self.config.get("backtest", {}).get("default_interval", "5m")
        interval_min = parse_interval_minutes(interval)
        mkt = Market.SPOT if market == "spot" else Market.USDT_M

        paper = PaperTradingExecutor(self.config, self.db, run_id=run_id)
        report = BacktestReport(
            run_id=run_id,
            symbol=symbol,
            market=market,
            start=start or ms_to_datetime(candles[0].open_time),
            end=end or ms_to_datetime(candles[-1].close_time),
            initial_balance=paper.initial_balance,
            final_balance=paper.initial_balance,
        )

        with self.db.session() as conn:
            paper.init_run(conn)

            for i in range(self.MIN_HISTORY, len(candles)):
                window = candles[: i + 1]
                cur = candles[i]
                signal_time = ms_to_datetime(cur.close_time)

                # 更新持仓峰值并检查卖出（仅 spot 交易）
                for pos in list(paper.get_open_positions()):
                    paper.update_peak(pos["id"], cur.close)
                    pos["peak_price"] = paper._positions[pos["id"]]["peak_price"]
                    sell = self.sell_detector.check(symbol, window, pos, signal_time, interval_min)
                    if sell:
                        ts = TradeSignal(
                            symbol=symbol,
                            market="spot",
                            side="sell",
                            price=sell.price,
                            alert_type=sell.alert_type,
                            alert_level=sell.level,
                            score=sell.score,
                            signal_time=signal_time,
                            reason=sell.reason,
                        )
                        rec = paper.on_sell_signal(ts, pos["id"], conn)
                        if rec:
                            if rec.pnl_usdt and rec.pnl_usdt > 0:
                                report.win_count += 1
                            elif rec.pnl_usdt is not None:
                                report.loss_count += 1
                            report.trades.append(
                                {
                                    "time": signal_time.isoformat(),
                                    "side": "sell",
                                    "price": rec.price,
                                    "cost_usdt": rec.cost_usdt,
                                    "pnl_pct": rec.pnl_pct,
                                    "balance_after": rec.balance_after,
                                    "type": sell.alert_type,
                                }
                            )

                metrics = compute_pump_metrics(window, mkt, self.config.get("pump", {}), interval_min)
                if not has_pump_trigger(metrics):
                    continue

                alert_type = "PUMP_SPOT" if mkt == Market.SPOT else "PUMP_USDT_M"
                score = self.scoring.score_buy(window, metrics, mkt, alert_type=alert_type)
                s_grade = alert_type in self.config.get("scoring", {}).get("dimensions", {}).get(
                    "catalyst", {}
                ).get("s_grade_triggers", []) and False
                level_str = self.scoring.level_from_score(score, s_grade=s_grade)
                level = AlertLevel(level_str)

                signal = AlertSignal(
                    symbol=symbol,
                    market=mkt,
                    alert_type=alert_type,
                    level=level,
                    score=score,
                    price=cur.close,
                    metrics=metrics,
                    signal_time=signal_time,
                    message=f"{alert_type} {metrics.triggered_windows}",
                    patterns=score.details.get("patterns", []),
                )

                if self.alert_manager.should_emit(signal):
                    self.alert_manager.log_alert(conn, signal, run_id)
                    report.alerts.append(
                        {
                            "time": signal_time.isoformat(),
                            "level": level.value,
                            "type": alert_type,
                            "price": cur.close,
                            "score": score.total,
                            "windows": metrics.triggered_windows,
                        }
                    )

                    if mkt == Market.SPOT:
                        ts = TradeSignal(
                            symbol=symbol,
                            market="spot",
                            side="buy",
                            price=cur.close,
                            alert_type=alert_type,
                            alert_level=level,
                            score=score,
                            signal_time=signal_time,
                        )
                        rec = paper.on_buy_signal(ts, conn)
                        if rec:
                            report.trades.append(
                                {
                                    "time": signal_time.isoformat(),
                                    "side": "buy",
                                    "price": rec.price,
                                    "cost_usdt": rec.cost_usdt,
                                    "balance_after": rec.balance_after,
                                    "type": alert_type,
                                }
                            )

            # 回测结束强制平仓
            last_price = candles[-1].close
            last_time = ms_to_datetime(candles[-1].close_time)
            closed = paper.close_all_at_price(symbol, last_price, last_time, conn)
            for rec in closed:
                report.trades.append(
                    {
                        "time": last_time.isoformat(),
                        "side": "sell",
                        "price": rec.price,
                        "cost_usdt": rec.cost_usdt,
                        "pnl_pct": rec.pnl_pct,
                        "balance_after": rec.balance_after,
                        "type": "BACKTEST_END",
                    }
                )
                if rec.pnl_usdt and rec.pnl_usdt > 0:
                    report.win_count += 1
                elif rec.pnl_usdt is not None:
                    report.loss_count += 1

            report.final_balance = paper.get_balance()
            conn.execute(
                """INSERT OR REPLACE INTO backtest_runs
                   (id, symbol, market, start_time, end_time, initial_balance,
                    final_balance, total_trades, win_rate, report_path, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    symbol,
                    market,
                    report.start.isoformat(),
                    report.end.isoformat(),
                    report.initial_balance,
                    report.final_balance,
                    len(report.trades),
                    report.win_rate,
                    "",
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

        report_dir = self.config.get("backtest", {}).get("report_dir", "data/backtest_reports")
        path = report.save(report_dir)
        with self.db.session() as conn:
            conn.execute(
                "UPDATE backtest_runs SET report_path=? WHERE id=?",
                (str(path), run_id),
            )

        return report


def run_backtest_cli(
    symbol: str,
    start: str,
    end: str,
    *,
    market: str = "spot",
    config_path: str | None = None,
    aggressive: bool = False,
) -> BacktestReport:
    config = load_config(config_path)
    bcfg = config.get("binance", {})
    client = BinanceRestClient(
        bcfg.get("spot_base_url", "https://api.binance.com"),
        bcfg.get("futures_base_url", "https://fapi.binance.com"),
        bcfg.get("request_delay", 0.05),
    )
    try:
        from backtest.data_loader import load_candles

        start_dt = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
        end_dt = datetime.fromisoformat(end).replace(tzinfo=timezone.utc)
        interval = config.get("backtest", {}).get("default_interval", "5m")
        candles = load_candles(client, symbol, interval, start_dt, end_dt, market=market)
        if not candles:
            raise RuntimeError(f"No candles for {symbol}")
        runner = BacktestRunner(config, aggressive=aggressive)
        return runner.run(symbol, candles, market=market, start=start_dt, end=end_dt)
    finally:
        client.close()
