#!/usr/bin/env python3
"""Backtest: old vs new buy rules vs tiered take-profit (S/score≥90 → 12%)."""

from __future__ import annotations

import argparse
import copy
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from core.aggressive import apply_aggressive_mode
from core.config import load_config
from core.models import AlertLevel, Market, ScoreBreakdown
from core.pump_detector import passes_tf_buy_confirm
from scripts.alert_day_replay import (
    AlertDayReplayer,
    AlertRow,
    ClosedTrade,
    ReplayResult,
    print_result,
)
from trading.buy_guards import _score_in_excluded_ranges, passes_buy_guards
from trading.fees import buy_fill, realized_pnl, sell_fill


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


OLD_STRATEGY_OVERLAY: dict[str, Any] = {
    "aggressive_mode": {
        "trading": {
            "position_by_level": {"S": 0.12, "A": 0.10, "B": 0.10},
            "stop_buy_after_loss": {
                "enabled": True,
                "cooldown_hours": 4,
                "min_loss_pct": -5,
                "scope": "global",
            },
            "buy_triggers": {
                "require_1h_confirm": False,
                "repeat_alert_hours": 0,
                "max_rsi": 75,
                "rsi_exempt_min_score": None,
                "min_quote_volume_24h": None,
            },
        },
        "sell_risk": {
            "stop_loss_pct": 8,
            "take_profit_pct": 25,
            "trailing_stop_pct": 12,
            "min_trail_profit_pct": 12,
        },
    },
}


@dataclass
class HybridPosition:
    symbol: str
    entry_price: float
    entry_cost: float
    quantity: float
    peak_price: float
    entry_time: datetime
    alert_id: int
    alert_level: str
    score: float
    take_profit_pct: float


class HybridStrategyReplayer(AlertDayReplayer):
    """Replay with paper-trading buy guards, symbol cooldown, tiered TP."""

    def __init__(
        self,
        config: dict[str, Any],
        *,
        overlay: dict[str, Any] | None = None,
        tiered_tp: bool = False,
        tp_high: float = 12.0,
        tp_default: float = 25.0,
        aggressive: bool = True,
    ) -> None:
        cfg = copy.deepcopy(config)
        cfg["aggressive_mode"] = {**cfg.get("aggressive_mode", {}), "enabled": True}
        if overlay:
            deep_merge(cfg["aggressive_mode"], overlay.get("aggressive_mode", overlay))
        if aggressive:
            cfg = apply_aggressive_mode(cfg)
        super().__init__(cfg, aggressive=aggressive)

        trading = self.config.get("trading", {})
        self.buy_triggers = trading.get("buy_triggers", {})
        loss_cfg = trading.get("stop_buy_after_loss", {})
        self.stop_buy_after_loss = bool(loss_cfg.get("enabled", False))
        self.loss_cooldown_hours = float(loss_cfg.get("cooldown_hours", 1))
        self.loss_cooldown_min_pnl_pct = float(loss_cfg.get("min_loss_pct", -5))
        self.loss_cooldown_scope = loss_cfg.get("scope", "symbol")
        self.tiered_tp = tiered_tp
        self.tp_high = tp_high
        self.tp_default = tp_default
        self._symbol_cooldown: dict[str, datetime] = {}
        self._global_cooldown_until: datetime | None = None
        self._symbol_pump_alerts: dict[str, dict[str, Any]] = {}

    def _tp_for_alert(self, alert: AlertRow) -> float:
        if not self.tiered_tp:
            return float(self.sell_detector.risk.get("take_profit_pct") or self.tp_default)
        if alert.alert_level == "S" or alert.score >= 90:
            return self.tp_high
        return self.tp_default

    def _buy_lock_reason(self, symbol: str, now: datetime) -> str | None:
        if self.loss_cooldown_scope == "symbol":
            until = self._symbol_cooldown.get(symbol)
            if until is not None:
                if now < until:
                    return f"symbol cooldown until {until.strftime('%H:%M UTC')}"
                del self._symbol_cooldown[symbol]
        elif self._global_cooldown_until is not None:
            if now < self._global_cooldown_until:
                return f"global cooldown until {self._global_cooldown_until.strftime('%H:%M UTC')}"
            self._global_cooldown_until = None
        return None

    def _lock_after_loss(self, symbol: str, exit_time: datetime, pnl_pct: float) -> None:
        if not self.stop_buy_after_loss or pnl_pct > self.loss_cooldown_min_pnl_pct:
            return
        until = exit_time + timedelta(hours=self.loss_cooldown_hours)
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        if self.loss_cooldown_scope == "symbol":
            existing = self._symbol_cooldown.get(symbol)
            if existing is None or until > existing:
                self._symbol_cooldown[symbol] = until
        elif self._global_cooldown_until is None or until > self._global_cooldown_until:
            self._global_cooldown_until = until

    def _prior_alert_context(self, symbol: str, signal_time: datetime) -> tuple[float | None, float | None]:
        prior = self._symbol_pump_alerts.get(symbol)
        if not prior:
            return None, None
        prior_time = prior["time"]
        if prior_time.tzinfo is None:
            prior_time = prior_time.replace(tzinfo=timezone.utc)
        hours = (signal_time - prior_time).total_seconds() / 3600.0
        return prior.get("chg_4h"), hours

    def _record_pump_alert(self, symbol: str, signal_time: datetime, metrics) -> None:
        if metrics is None:
            return
        self._symbol_pump_alerts[symbol] = {
            "time": signal_time,
            "chg_4h": float(getattr(metrics, "change_4h_pct", 0) or 0),
        }

    def _score_breakdown(self, alert: AlertRow, range_start: datetime) -> ScoreBreakdown | None:
        candles = self._candles_up_to(alert.symbol, "5m", alert.signal_time, range_start)
        metrics = self._metrics_at(alert.symbol, alert.signal_time, range_start)
        if metrics is None or len(candles) < 49:
            return None
        return self.scoring.score_buy(
            candles, metrics, Market.SPOT, alert_type=alert.alert_type
        )

    def _buy_skip_reason(
        self,
        alert: AlertRow,
        balance: float,
        positions: list[HybridPosition],
        range_start: datetime,
    ) -> str | None:
        symbol = alert.symbol
        now = alert.signal_time
        lock = self._buy_lock_reason(symbol, now)
        if lock:
            return lock

        level = alert.alert_level
        if level not in self.buy_triggers.get("alert_levels", ["S", "A", "B"]):
            return f"level {level} not allowed"
        if alert.alert_type not in self.buy_triggers.get("alert_types", []):
            return f"type {alert.alert_type} not allowed"
        if level == "S":
            s_types = self.buy_triggers.get("s_grade_buy_types", ["LISTING_LIVE"])
            if alert.alert_type not in s_types:
                return f"S only buys {s_types}"

        min_score = self.buy_triggers.get("min_score")
        if min_score is not None and alert.score < float(min_score):
            return f"score {alert.score:.1f} < {min_score}"
        excluded, reason = _score_in_excluded_ranges(alert.score, self.buy_triggers)
        if excluded:
            return reason

        metrics = self._metrics_at(symbol, now, range_start)
        score_bd = self._score_breakdown(alert, range_start)
        if metrics is not None and alert.alert_type != "LISTING_LIVE":
            min_vol = self.buy_triggers.get("min_quote_volume_24h")
            if min_vol is not None:
                # 回测无 24h 成交额缓存，略过 volume 硬过滤（实盘仍生效）
                pass
            if score_bd is not None:
                ok, guard_reason = passes_buy_guards(metrics, score_bd, self.buy_triggers)
                if not ok:
                    return guard_reason
            repeat_h = float(self.buy_triggers.get("repeat_alert_hours", 0))
            pullback = float(self.buy_triggers.get("repeat_pullback_4h_pct", 2.0))
            prior_chg, prior_hours = self._prior_alert_context(symbol, now)
            if (
                repeat_h > 0
                and prior_hours is not None
                and prior_hours < repeat_h
                and prior_chg is not None
            ):
                if metrics.change_4h_pct >= float(prior_chg) - pullback:
                    return (
                        f"repeat chase (4h {metrics.change_4h_pct:.1f}% "
                        f"vs prior {prior_chg:.1f}%, need -{pullback}%)"
                    )
            if self.buy_triggers.get("require_1h_confirm"):
                exempt = self.buy_triggers.get("confirm_1h_exempt_min_score")
                if exempt is None or alert.score < float(exempt):
                    if not passes_tf_buy_confirm(metrics, self.buy_triggers, "1h"):
                        return f"no 1h confirm (1h={metrics.change_1h_pct:.1f}%)"
            if self.buy_triggers.get("require_4h_confirm"):
                if not passes_tf_buy_confirm(metrics, self.buy_triggers, "4h"):
                    return f"no 4h confirm (4h={metrics.change_4h_pct:.1f}%)"

        if len(positions) >= self.max_open:
            return f"max open ({len(positions)}/{self.max_open})"
        if sum(1 for p in positions if p.symbol == symbol) >= self.max_per_symbol:
            return f"already holding {symbol}"
        cost = self._position_size(balance, level)
        min_cost = self.buy_triggers.get("min_cost_usdt", 100)
        if balance < max(min_cost, cost * 0.5):
            return f"insufficient balance ({balance:.1f})"
        return None

    def _eval_sells_hybrid(
        self,
        *,
        positions: list[HybridPosition],
        balance: float,
        closed: list[ClosedTrade],
        until: datetime,
        last_check: dict[str, datetime],
        range_start: datetime,
        patrol_interval: str,
    ) -> tuple[float, list[HybridPosition]]:
        from backtest.data_loader import parse_interval_minutes

        interval_min = parse_interval_minutes(patrol_interval)
        still_open: list[HybridPosition] = []
        default_tp = self.sell_detector.risk.get("take_profit_pct")

        for pos in positions:
            sym = pos.symbol
            start = last_check.get(sym, pos.entry_time)
            candles = self._candles_up_to(sym, patrol_interval, until, range_start)
            sold = False
            window: list = []
            saved_tp = self.sell_detector.risk.get("take_profit_pct")
            self.sell_detector.risk["take_profit_pct"] = pos.take_profit_pct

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
                    self._lock_after_loss(sym, ct, pnl_p)
                    last_check[sym] = ct
                    sold = True
                    break

            self.sell_detector.risk["take_profit_pct"] = saved_tp if saved_tp is not None else default_tp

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
        patrol_interval: str = "1h",
        range_start: datetime,
        range_end: datetime,
    ) -> ReplayResult:
        self._symbol_cooldown.clear()
        self._global_cooldown_until = None
        self._symbol_pump_alerts.clear()

        balance = self.initial
        positions: list[HybridPosition] = []
        closed: list[ClosedTrade] = []
        skipped: list[str] = []
        last_check: dict[str, datetime] = {}
        buy_attempts = 0
        buy_fills = 0
        buy_types = set(self.buy_triggers.get("alert_types", ["PUMP_SPOT", "RESONANCE", "LISTING_LIVE"]))

        for alert in alerts:
            balance, positions = self._eval_sells_hybrid(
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
            reason = self._buy_skip_reason(alert, balance, positions, range_start)
            if reason:
                skipped.append(f"{alert.symbol}@{alert.signal_time.strftime('%m-%d %H:%M')} ({reason})")
                metrics = self._metrics_at(alert.symbol, alert.signal_time, range_start)
                self._record_pump_alert(alert.symbol, alert.signal_time, metrics)
                continue

            cost = min(self._position_size(balance, alert.alert_level), balance)
            qty, _ = buy_fill(cost, alert.price, self.fee_rate)
            if qty <= 0:
                continue
            balance -= cost
            positions.append(
                HybridPosition(
                    symbol=alert.symbol,
                    entry_price=alert.price,
                    entry_cost=cost,
                    quantity=qty,
                    peak_price=alert.price,
                    entry_time=alert.signal_time,
                    alert_id=alert.id,
                    alert_level=alert.alert_level,
                    score=alert.score,
                    take_profit_pct=self._tp_for_alert(alert),
                )
            )
            last_check[alert.symbol] = alert.signal_time
            buy_fills += 1
            metrics = self._metrics_at(alert.symbol, alert.signal_time, range_start)
            self._record_pump_alert(alert.symbol, alert.signal_time, metrics)

        balance, positions = self._eval_sells_hybrid(
            positions=positions,
            balance=balance,
            closed=closed,
            until=range_end,
            last_check=last_check,
            range_start=range_start,
            patrol_interval=patrol_interval,
        )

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


def load_alerts_range(db_path: str, start_day: str, end_day: str) -> list[AlertRow]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, price, signal_time
           FROM alert_log
           WHERE date(signal_time) >= ? AND date(signal_time) <= ?
           ORDER BY signal_time ASC, id ASC""",
        (start_day, end_day),
    ).fetchall()
    conn.close()
    out: list[AlertRow] = []
    for r in rows:
        if str(r["alert_type"]).startswith("SELL_"):
            continue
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


def run_scenario(
    config: dict,
    alerts: list[AlertRow],
    symbols: list[str],
    range_start: datetime,
    range_end: datetime,
    *,
    name: str,
    overlay: dict | None = None,
    tiered_tp: bool = False,
    initial: float,
) -> ReplayResult:
    replayer = HybridStrategyReplayer(config, overlay=overlay, tiered_tp=tiered_tp)
    replayer.initial = initial
    for sym in symbols:
        replayer._ensure_klines(sym, "5m", range_start, range_end)
        replayer._ensure_klines(sym, "1h", range_start, range_end)
    result = replayer.replay(
        alerts,
        name=name,
        patrol_interval="1h",
        range_start=range_start,
        range_end=range_end,
    )
    replayer.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2026-08-14")
    parser.add_argument("--end", default="2026-08-18")
    parser.add_argument("--db", default="data/trades.db")
    parser.add_argument("--initial", type=float, default=1500.0)
    args = parser.parse_args()

    config = load_config()
    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.strptime(args.end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    range_start = start - timedelta(hours=30)
    range_end = end + timedelta(days=1, hours=6)

    alerts = load_alerts_range(args.db, args.start, args.end)
    symbols = sorted({a.symbol for a in alerts})

    print(f"回测区间 {args.start} ~ {args.end} (UTC)")
    print(f"买入类告警 {len(alerts)} 条 | 币种 {len(symbols)} | 初始 {args.initial:.0f} U")
    print("巡检 1h | 含 symbol 冷却 / repeat 防追 / 1h 确认 / RSI 过滤\n")

    scenarios = [
        ("旧策略 (10%仓/8%止损/全局4h冷却/无防追)", OLD_STRATEGY_OVERLAY, False),
        ("新买入规则 (5%仓/12%止损/symbol 1h冷却/防追)", None, False),
        ("新规则 + 分级止盈 (S或≥90分→12%, 其余25%)", None, True),
    ]

    results: list[ReplayResult] = []
    for name, overlay, tiered in scenarios:
        print(f"运行: {name} ...")
        r = run_scenario(
            config,
            alerts,
            symbols,
            range_start,
            range_end,
            name=name,
            overlay=overlay,
            tiered_tp=tiered,
            initial=args.initial,
        )
        results.append(r)
        print_result(r)

    print("\n=== 汇总对比 ===")
    print(f"{'策略':<42} {'期末(U)':>10} {'收益':>8} {'胜率':>8} {'成交':>5} {'跳过':>5} {'止盈':>4} {'止损':>4}")
    for r in results:
        tp_n = sum(1 for t in r.closed if t.exit_type == "SELL_TAKE_PROFIT")
        sl_n = sum(1 for t in r.closed if t.exit_type == "SELL_STOP_LOSS")
        wr = r.win_rate
        wr_s = f"{wr:.0f}%" if wr is not None else "—"
        print(
            f"{r.name:<42} {r.final:>10.2f} {r.return_pct:>+7.2f}% {wr_s:>8} "
            f"{r.buy_fills:>5} {len(r.skipped_buys):>5} {tp_n:>4} {sl_n:>4}"
        )

    best = max(results, key=lambda x: x.final)
    old, new, tiered_r = results
    print(f"\n最优: {best.name} → {best.final:.2f} U ({best.return_pct:+.2f}%)")
    print(f"新规则 vs 旧: {new.final - old.final:+.2f} U ({new.return_pct - old.return_pct:+.2f} pct)")
    print(f"分级止盈 vs 新规则: {tiered_r.final - new.final:+.2f} U ({tiered_r.return_pct - new.return_pct:+.2f} pct)")

    # 关键亏损单对比
    focus = {"PIXELUSDT", "BOMEUSDT", "TUTUSDT", "ACEUSDT", "PORTALUSDT", "ONGUSDT"}
    print("\n=== 重点币种 (三策略对比) ===")
    for sym in sorted(focus):
        rows = []
        for r in results:
            trades = [t for t in r.closed if t.symbol == sym and t.exit_type != "MARK_END"]
            if trades:
                t = trades[-1]
                rows.append(f"{r.name[:12]}: {t.pnl_pct:+.1f}% ({t.pnl_usdt:+.2f}U) [{t.exit_type}]")
            else:
                skipped = [s for s in r.skipped_buys if s.startswith(sym)]
                if skipped:
                    rows.append(f"{r.name[:12]}: 跳过 ({skipped[0].split('(')[1].rstrip(')')})")
                else:
                    rows.append(f"{r.name[:12]}: 未交易")
        if any("未交易" not in x or "跳过" in x for x in rows):
            print(f"  {sym}:")
            for line in rows:
                print(f"    {line}")


if __name__ == "__main__":
    main()
