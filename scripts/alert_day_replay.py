#!/usr/bin/env python3
"""Replay a day's alerts: baseline (5m patrol) vs hybrid (1h confirm + 1h patrol)."""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from backtest.data_loader import load_candles, parse_interval_minutes
from binance.rest_client import BinanceRestClient
from core.aggressive import apply_aggressive_mode
from core.config import load_config
from core.models import AlertLevel, Candle, Market, ScoreBreakdown
from core.pump_detector import compute_pump_metrics, passes_tf_buy_confirm
from core.scoring.engine import ScoringEngine
from core.sell_detector import SellDetector
from trading.fees import buy_fill, realized_pnl, sell_fill
from trading.models import TradeSignal


@dataclass
class AlertRow:
    id: int
    symbol: str
    alert_type: str
    alert_level: str
    score: float
    price: float
    signal_time: datetime


@dataclass
class Position:
    symbol: str
    entry_price: float
    entry_cost: float
    quantity: float
    peak_price: float
    entry_time: datetime
    alert_id: int
    entry_score: float = 0.0


@dataclass
class ClosedTrade:
    symbol: str
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    pnl_usdt: float
    pnl_pct: float
    exit_type: str
    alert_id: int


@dataclass
class ReplayResult:
    name: str
    initial: float
    final: float
    closed: list[ClosedTrade] = field(default_factory=list)
    skipped_buys: list[str] = field(default_factory=list)
    buy_attempts: int = 0
    buy_fills: int = 0

    @property
    def return_pct(self) -> float:
        return (self.final - self.initial) / self.initial * 100 if self.initial else 0.0

    @property
    def win_rate(self) -> float | None:
        if not self.closed:
            return None
        wins = sum(1 for t in self.closed if t.pnl_usdt > 0)
        return wins / len(self.closed) * 100


class AlertDayReplayer:
    def __init__(self, config: dict[str, Any], *, aggressive: bool = True) -> None:
        if aggressive:
            config = apply_aggressive_mode(
                {**config, "aggressive_mode": {**config.get("aggressive_mode", {}), "enabled": True}}
            )
        self.config = config
        self.rest = BinanceRestClient(
            config["binance"]["spot_base_url"],
            config["binance"]["futures_base_url"],
            config["binance"].get("request_delay", 0.05),
        )
        self.scoring = ScoringEngine(config)
        self.scoring.set_pump_config(config.get("pump", {}))
        self.sell_detector = SellDetector(config, self.scoring, aggressive=True)
        paper = config.get("trading", {}).get("paper", {})
        self.initial = float(paper.get("initial_balance_usdt", 1500))
        self.fee_rate = float(paper.get("fee_rate", 0.001))
        trading = config.get("trading", {})
        self.buy_triggers = trading.get("buy_triggers", {})
        self.position_by_level = trading.get("position_by_level", {})
        self.max_open = int(trading.get("max_open_positions", 5))
        self.max_per_symbol = int(trading.get("max_position_per_symbol", 1))
        self._klines: dict[tuple[str, str], list[Candle]] = {}

    def close(self) -> None:
        self.rest.close()

    def load_alerts(self, db_path: str, day: str) -> list[AlertRow]:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT id, symbol, alert_type, alert_level, score, price, signal_time
               FROM alert_log
               WHERE date(signal_time) = ?
               ORDER BY signal_time ASC, id ASC""",
            (day,),
        ).fetchall()
        conn.close()
        out: list[AlertRow] = []
        for r in rows:
            out.append(
                AlertRow(
                    id=int(r["id"]),
                    symbol=r["symbol"],
                    alert_type=r["alert_type"],
                    alert_level=r["alert_level"],
                    score=float(r["score"] or 0),
                    price=float(r["price"] or 0),
                    signal_time=datetime.fromisoformat(r["signal_time"]),
                )
            )
        return out

    def _ensure_klines(self, symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        key = (symbol, interval)
        if key not in self._klines:
            self._klines[key] = load_candles(self.rest, symbol, interval, start, end, market="spot")
        return self._klines[key]

    def _candles_up_to(self, symbol: str, interval: str, ts: datetime, start: datetime) -> list[Candle]:
        all_c = self._ensure_klines(symbol, interval, start, ts + timedelta(hours=48))
        ts_ms = int(ts.timestamp() * 1000)
        return [c for c in all_c if c.close_time <= ts_ms]

    def _position_size(self, balance: float, level: str) -> float:
        if self.position_by_level:
            pct = float(self.position_by_level.get(level, self.position_by_level.get("A", 0.1)))
            return balance * pct
        return balance * 0.1

    def _can_buy(self, alert: AlertRow, balance: float, positions: list[Position]) -> bool:
        level = alert.alert_level
        if level not in self.buy_triggers.get("alert_levels", ["S", "A", "B"]):
            return False
        if alert.alert_type not in self.buy_triggers.get("alert_types", []):
            return False
        if level == "B":
            min_b = self.buy_triggers.get("min_score_b", self.buy_triggers.get("min_score", 60))
            if alert.score < min_b:
                return False
        elif alert.score < self.buy_triggers.get("min_score", 60):
            return False
        if len(positions) >= self.max_open:
            return False
        if sum(1 for p in positions if p.symbol == alert.symbol) >= self.max_per_symbol:
            return False
        cost = self._position_size(balance, level)
        if balance < max(self.buy_triggers.get("min_cost_usdt", 100), cost * 0.5):
            return False
        return True

    def _metrics_at(self, symbol: str, ts: datetime, range_start: datetime) -> Any:
        candles = self._candles_up_to(symbol, "5m", ts, range_start)
        if len(candles) < 49:
            return None
        return compute_pump_metrics(candles, Market.SPOT, self.config.get("pump", {}), 5)

    def _passes_tf_confirm(self, symbol: str, ts: datetime, range_start: datetime, tf: str) -> bool:
        metrics = self._metrics_at(symbol, ts, range_start)
        if metrics is None:
            return False
        return passes_tf_buy_confirm(metrics, self.buy_triggers, tf)

    def _mark_open(
        self,
        positions: list[Position],
        ts: datetime,
        range_start: datetime,
        patrol_interval: str,
    ) -> float:
        total = 0.0
        for pos in positions:
            candles = self._candles_up_to(pos.symbol, patrol_interval, ts, range_start)
            if candles:
                price = candles[-1].close
            else:
                price = pos.entry_price
            total += pos.quantity * price
        return total

    def _eval_sells(
        self,
        *,
        positions: list[Position],
        balance: float,
        closed: list[ClosedTrade],
        until: datetime,
        last_check: dict[str, datetime],
        range_start: datetime,
        patrol_interval: str,
    ) -> tuple[float, list[Position]]:
        interval_min = parse_interval_minutes(patrol_interval)
        still_open: list[Position] = []
        for pos in positions:
            sym = pos.symbol
            start = last_check.get(sym, pos.entry_time)
            candles = self._candles_up_to(sym, patrol_interval, until, range_start)
            eval_candles = [c for c in candles if datetime.fromtimestamp(c.close_time / 1000, tz=timezone.utc) > start]
            sold = False
            window: list[Candle] = []
            for c in candles:
                window.append(c)
                ct = datetime.fromtimestamp(c.close_time / 1000, tz=timezone.utc)
                if ct <= start:
                    continue
                if ct > until:
                    break
                mark = max(c.high, c.close)
                if mark > pos.peak_price:
                    pos.peak_price = mark
                pos_dict = {
                    "entry_price": pos.entry_price,
                    "entry_cost_usdt": pos.entry_cost,
                    "quantity": pos.quantity,
                    "peak_price": pos.peak_price,
                    "entry_time": pos.entry_time.isoformat(),
                }
                sell = self.sell_detector.check(sym, window, pos_dict, ct, interval_min)
                if sell:
                    _, net, _ = sell_fill(pos.quantity, sell.price, self.fee_rate)
                    pnl_u, pnl_p = realized_pnl(pos.entry_cost, net)
                    balance += net
                    closed.append(
                        ClosedTrade(
                            symbol=sym,
                            entry_time=pos.entry_time,
                            exit_time=ct,
                            entry_price=pos.entry_price,
                            exit_price=sell.price,
                            pnl_usdt=pnl_u,
                            pnl_pct=pnl_p,
                            exit_type=sell.alert_type,
                            alert_id=pos.alert_id,
                        )
                    )
                    last_check[sym] = ct
                    sold = True
                    break
            if not sold:
                still_open.append(pos)
                if sym in last_check:
                    last_check[sym] = until
        return balance, still_open

    def replay(
        self,
        alerts: list[AlertRow],
        *,
        name: str,
        patrol_interval: str = "5m",
        require_tf_confirm: str | None = None,
        range_start: datetime,
        range_end: datetime,
    ) -> ReplayResult:
        balance = self.initial
        positions: list[Position] = []
        closed: list[ClosedTrade] = []
        skipped: list[str] = []
        last_check: dict[str, datetime] = {}
        buy_attempts = 0
        buy_fills = 0

        buy_types = set(self.buy_triggers.get("alert_types", ["PUMP_SPOT", "RESONANCE", "LISTING_LIVE"]))

        for alert in alerts:
            balance, positions = self._eval_sells(
                positions=positions,
                balance=balance,
                closed=closed,
                until=alert.signal_time,
                last_check=last_check,
                range_start=range_start,
                patrol_interval=patrol_interval,
            )

            if alert.alert_type not in buy_types:
                continue

            buy_attempts += 1
            if require_tf_confirm and not self._passes_tf_confirm(
                alert.symbol, alert.signal_time, range_start, require_tf_confirm
            ):
                skipped.append(
                    f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (无{require_tf_confirm}确认)"
                )
                continue
            if not self._can_buy(alert, balance, positions):
                skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%H:%M')} (资金/限额)")
                continue

            cost = min(self._position_size(balance, alert.alert_level), balance)
            qty, _ = buy_fill(cost, alert.price, self.fee_rate)
            if qty <= 0:
                continue
            balance -= cost
            positions.append(
                Position(
                    symbol=alert.symbol,
                    entry_price=alert.price,
                    entry_cost=cost,
                    quantity=qty,
                    peak_price=alert.price,
                    entry_time=alert.signal_time,
                    alert_id=alert.id,
                )
            )
            last_check[alert.symbol] = alert.signal_time
            buy_fills += 1

        balance, positions = self._eval_sells(
            positions=positions,
            balance=balance,
            closed=closed,
            until=range_end,
            last_check=last_check,
            range_start=range_start,
            patrol_interval=patrol_interval,
        )

        # Mark remaining at last candle close
        for pos in positions:
            candles = self._candles_up_to(pos.symbol, patrol_interval, range_end, range_start)
            price = candles[-1].close if candles else pos.entry_price
            _, net, _ = sell_fill(pos.quantity, price, self.fee_rate)
            pnl_u, pnl_p = realized_pnl(pos.entry_cost, net)
            balance += net
            closed.append(
                ClosedTrade(
                    symbol=pos.symbol,
                    entry_time=pos.entry_time,
                    exit_time=range_end,
                    entry_price=pos.entry_price,
                    exit_price=price,
                    pnl_usdt=pnl_u,
                    pnl_pct=pnl_p,
                    exit_type="MARK_END",
                    alert_id=pos.alert_id,
                )
            )

        return ReplayResult(
            name=name,
            initial=self.initial,
            final=round(balance, 2),
            closed=closed,
            skipped_buys=skipped,
            buy_attempts=buy_attempts,
            buy_fills=buy_fills,
        )


def print_result(r: ReplayResult) -> None:
    print(f"\n=== {r.name} ===")
    print(f"初始 {r.initial:.2f} U → 期末 {r.final:.2f} U | 收益 {r.return_pct:+.2f}%")
    print(f"买入尝试 {r.buy_attempts} | 成交 {r.buy_fills} | 平仓 {len(r.closed)}")
    wr = r.win_rate
    print(f"胜率 {wr:.1f}%" if wr is not None else "胜率 —")
    if r.closed:
        print("平仓明细:")
        for t in r.closed:
            print(
                f"  {t.symbol:14} {t.entry_time.strftime('%m-%d %H:%M')}→{t.exit_time.strftime('%m-%d %H:%M')} "
                f"{t.pnl_pct:+.1f}% ({t.pnl_usdt:+.2f}U) [{t.exit_type}]"
            )
    if r.skipped_buys:
        print(f"跳过买入 {len(r.skipped_buys)} 笔 (展示前8条):")
        for s in r.skipped_buys[:8]:
            print(f"  - {s}")
        if len(r.skipped_buys) > 8:
            print(f"  ... 另有 {len(r.skipped_buys) - 8} 条")


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay alert-day backtest")
    parser.add_argument("--day", default="2026-08-10", help="UTC date YYYY-MM-DD")
    parser.add_argument("--db", default="data/trades.db")
    args = parser.parse_args()

    config = load_config()
    day = datetime.strptime(args.day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    range_start = day - timedelta(hours=30)
    range_end = day + timedelta(days=1, hours=6)

    replayer = AlertDayReplayer(config, aggressive=True)
    alerts = replayer.load_alerts(args.db, args.day)
    pump_alerts = [a for a in alerts if a.alert_type != "SELL_STOP_LOSS" and not a.alert_type.startswith("SELL_")]
    sell_alerts = [a for a in alerts if a.alert_type.startswith("SELL_")]

    print(f"日期 {args.day} (UTC) | 告警 {len(alerts)} 条 (买入类 {len(pump_alerts)} / 卖出类 {len(sell_alerts)})")
    print(f"回测区间 {range_start.isoformat()} ~ {range_end.isoformat()}")
    print("参数: 妖币激进模式 + 当前 config.yaml 仓位/止盈止损")

    symbols = sorted({a.symbol for a in alerts})
    print(f"预拉 K 线 {len(symbols)} 个币种 ...")
    for sym in symbols:
        replayer._ensure_klines(sym, "5m", range_start, range_end)
        replayer._ensure_klines(sym, "4h", range_start, range_end)

    baseline = replayer.replay(
        alerts,
        name="基线 (5m 巡检 · 无长周期买入过滤)",
        patrol_interval="5m",
        require_tf_confirm=None,
        range_start=range_start,
        range_end=range_end,
    )
    hybrid = replayer.replay(
        alerts,
        name="混合 (4h 确认买入 · 4h 巡检)",
        patrol_interval="4h",
        require_tf_confirm="4h",
        range_start=range_start,
        range_end=range_end,
    )

    print_result(baseline)
    print_result(hybrid)

    diff = hybrid.final - baseline.final
    print(f"\n=== 对比 ===")
    print(f"混合 vs 基线 期末差额: {diff:+.2f} U ({hybrid.return_pct - baseline.return_pct:+.2f} pct)")
    if diff > 0:
        print("结论: 混合方案在该日回放中更优")
    elif diff < 0:
        print("结论: 基线方案在该日回放中更优")
    else:
        print("结论: 两方案该日收益持平")

    replayer.close()


if __name__ == "__main__":
    main()
