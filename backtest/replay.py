"""门禁回测：按 5m 回放历史行情，直接调用实盘的合约开仓与巡检代码。

覆盖路径（与 monitor 共用同一份代码）：
- 开仓：``intents_from_technical``（1h 结构 + 4h 趋势 + 急跌急拉 scalp）→ ``OpenFlowService.open_futures_intent``
- 平仓：``evaluate_futures_positions``（ROE 止损、保本、分批、脉冲、均线失效、移动止盈、超时）
- 执行：``PaperFuturesExecutor``（名义区间、槽位替换、手续费、资金费）

未覆盖：依赖实时 ticker 推送的告警跟单 / 泵后衰竭空 / 新币上线，以及现货。
"""

from __future__ import annotations

import asyncio
import bisect
import copy
import hashlib
import json
import logging
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

from analysis.db import Database
from backtest.dataset import ROOT, Dataset, SymbolData
from core.futures_patrol import evaluate_futures_positions
from core.futures_signals import technical_opens_enabled
from core.futures_strategy import intents_from_technical
from core.models import Candle
from core.profit_management import effective_stop_loss_pct
from live.services.open_flow import OpenFlowService
from trading.futures_fees import futures_fee_rate
from trading.futures_paper import PaperFuturesExecutor
from trading.wallets import DualWalletLedger

logger = logging.getLogger(__name__)

# 模拟器语义（撮合、止损成交价、时间推进）变化时递增；会触发「基线重建」
ENGINE_VERSION = 1

BAR_MS = 5 * 60_000
STOP_TYPES = {"FUT_STOP_LOSS", "FUT_BREAKEVEN_STOP"}
SHANGHAI = timezone(timedelta(hours=8))
INTERVAL_MIN = {
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h": 120,
    "4h": 240,
    "6h": 360,
    "8h": 480,
    "12h": 720,
    "1d": 1440,
}


def _raw(c: Candle) -> list[Any]:
    return [
        c.open_time,
        c.open,
        c.high,
        c.low,
        c.close,
        c.volume,
        c.close_time,
        c.quote_volume,
        c.trades,
        c.taker_buy_volume,
        c.taker_buy_quote_volume,
    ]


def _merge(rows: list[list[Any]], open_time: int, ms: int) -> list[Any]:
    return [
        open_time,
        rows[0][1],
        max(r[2] for r in rows),
        min(r[3] for r in rows),
        rows[-1][4],
        sum(r[5] for r in rows),
        open_time + ms - 1,
        sum(r[7] for r in rows),
        sum(r[8] for r in rows),
        sum(r[9] for r in rows),
        sum(r[10] for r in rows),
    ]


class SymbolSeries:
    """单个合约的 5m 序列，按任意时点切出「当时交易所会返回的」K 线（含未收盘的当前根）。"""

    def __init__(self, data: SymbolData) -> None:
        self.symbol = data.symbol
        self.candles = data.candles
        self.rows = [_raw(c) for c in data.candles]
        self.open_times = [c.open_time for c in data.candles]
        self.funding = data.funding
        self._qv_prefix = [0.0]
        for c in data.candles:
            self._qv_prefix.append(self._qv_prefix[-1] + c.quote_volume)
        self._agg: dict[int, tuple[list[list[Any]], list[int], list[int]]] = {}
        self._forming: dict[tuple[int, int], list[Any]] = {}

    def index_at(self, t_ms: int) -> int | None:
        i = bisect.bisect_right(self.open_times, t_ms) - 1
        return i if i >= 0 else None

    def bar_at(self, t_ms: int) -> int | None:
        i = self.index_at(t_ms)
        if i is None or self.open_times[i] != t_ms:
            return None
        return i

    def quote_volume_24h(self, i: int) -> float:
        lo = max(0, i + 1 - 288)
        return self._qv_prefix[i + 1] - self._qv_prefix[lo]

    def _aggregated(self, minutes: int) -> tuple[list[list[Any]], list[int], list[int]]:
        if minutes in self._agg:
            return self._agg[minutes]
        ms = minutes * 60_000
        full: list[list[Any]] = []
        bucket_of: list[int] = []
        bucket_start: list[int] = []
        key: int | None = None
        start = 0
        for i, row in enumerate(self.rows):
            k = row[0] // ms
            if k != key:
                if key is not None:
                    full.append(_merge(self.rows[start:i], key * ms, ms))
                key = k
                start = i
            bucket_of.append(len(full))
            bucket_start.append(start)
        if key is not None:
            full.append(_merge(self.rows[start:], key * ms, ms))
        self._agg[minutes] = (full, bucket_of, bucket_start)
        return self._agg[minutes]

    def klines(self, i: int, interval: str, limit: int) -> list[list[Any]]:
        minutes = INTERVAL_MIN[interval]
        if minutes == 5:
            return self.rows[max(0, i + 1 - limit) : i + 1]
        full, bucket_of, bucket_start = self._aggregated(minutes)
        b = bucket_of[i]
        bucket_done = i + 1 >= len(self.rows) or bucket_of[i + 1] != b
        if bucket_done:
            forming = full[b]
        else:
            key = (minutes, i)
            forming = self._forming.get(key)
            if forming is None:
                ms = minutes * 60_000
                forming = _merge(self.rows[bucket_start[i] : i + 1], full[b][0], ms)
                self._forming[key] = forming
        return full[max(0, b - limit + 1) : b] + [forming]


class ReplayRest:
    """替代 BinanceRestClient：只暴露策略代码用到的两个读接口，时间由回放游标决定。"""

    def __init__(self, series: dict[str, SymbolSeries]) -> None:
        self.series = series
        self.cursor_ms = 0
        self.mark_override: dict[str, float] = {}

    def _idx(self, symbol: str) -> int | None:
        s = self.series.get(symbol)
        return s.index_at(self.cursor_ms) if s else None

    def price(self, symbol: str) -> float:
        if symbol in self.mark_override:
            return self.mark_override[symbol]
        i = self._idx(symbol)
        return float(self.series[symbol].rows[i][4]) if i is not None else 0.0

    def get_klines(
        self, symbol: str, interval: str, market: str = "usdt_m", limit: int = 500
    ) -> list[list[Any]]:
        i = self._idx(symbol)
        if i is None:
            return []
        return self.series[symbol].klines(i, interval, int(limit))

    def get_futures_prices(self, symbols: list[str] | None = None) -> dict[str, float]:
        out: dict[str, float] = {}
        for sym in symbols or list(self.series):
            px = self.price(sym)
            if px > 0:
                out[sym] = px
        return out


class _Listings:
    def __init__(self, rest: ReplayRest) -> None:
        self._rest = rest

    def resolve_binance_price(self, symbol: str, market: str = "usdt_m") -> float:
        return self._rest.price(symbol)


class _Notify:
    def notify_trade(self, *args: Any, **kwargs: Any) -> None:
        return None

    def push_dashboard_event(self, *args: Any, **kwargs: Any) -> None:
        return None


def load_strategy_config(path: Path | str | None = None) -> dict[str, Any]:
    """直接读仓库内 config.yaml，不叠加 .env，保证 CI 与本地结果一致。"""
    with open(path or ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _prepare_config(config: dict[str, Any], sim: dict[str, Any]) -> dict[str, Any]:
    cfg = copy.deepcopy(config)
    # 回放用纸面执行器，账户熔断等按 paper 流水统计
    cfg.setdefault("trading", {})["mode"] = "paper"
    fut = cfg["trading"].setdefault("futures_paper", {})
    slip = float(sim.get("slippage_bps", 0)) / 10_000.0
    taker = futures_fee_rate(cfg, role="taker") + slip
    fut["fee_rate"] = taker
    fut["taker_fee_rate"] = taker
    fut["enabled"] = True
    fut["funding_enabled"] = bool(sim.get("funding", True))
    # 热点板块轮动依赖实时全市场涨幅，回放里不可得
    pm = cfg["trading"].setdefault("profit_management", {})
    pm.setdefault("sector_rotation", {})["enabled"] = False
    return cfg


def _stop_fill_price(
    pos: dict[str, Any],
    alert_type: str,
    *,
    bar_open: float,
    config: dict[str, Any],
    risk: dict[str, Any],
) -> float:
    """止损单在 K 线内被触发时的成交价：止损线价格；跳空越过止损线则按开盘价。"""
    side = str(pos.get("position_side") or "LONG").upper()
    entry = float(pos["entry_price"])
    fut_style = (config.get("trading") or {}).get("profit_management", {}).get("futures") or {}
    lev = int(pos.get("leverage") or 5)
    threshold = effective_stop_loss_pct(
        config, "futures", float(risk.get("stop_loss_pct", 8)), leverage=lev
    )
    if alert_type == "FUT_BREAKEVEN_STOP":
        if pos.get("_partial_taken"):
            buf = float((fut_style.get("breakeven_after_partial") or {}).get("buffer_pct", 0.2))
        else:
            buf = float((fut_style.get("breakeven_after_peak") or {}).get("buffer_pct", 0.2))
        threshold = min(threshold, max(0.0, buf))
    if side == "SHORT":
        stop_px = entry * (1 + threshold / 100.0)
        return max(bar_open, stop_px)
    stop_px = entry * (1 - threshold / 100.0)
    return min(bar_open, stop_px)


def _ms_to_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


class StrategyReplay:
    def __init__(
        self,
        dataset: Dataset,
        *,
        config: dict[str, Any] | None = None,
        work_dir: Path | str | None = None,
    ) -> None:
        self.dataset = dataset
        self.sim = dict(dataset.spec.get("simulation") or {})
        self.config = _prepare_config(config or load_strategy_config(), self.sim)
        self.series = {s: SymbolSeries(d) for s, d in sorted(dataset.symbols.items()) if d.candles}
        self.rest = ReplayRest(self.series)
        self._tmp = tempfile.TemporaryDirectory(dir=work_dir)
        self.db = Database(Path(self._tmp.name) / "replay.db")
        self.run_id = "gate"
        self.initial = float(self.sim.get("initial_balance_usdt", 2000))
        self.wallets = DualWalletLedger(self.db, run_id=self.run_id, futures_initial=self.initial)
        self.fut = PaperFuturesExecutor(self.config, self.db, self.wallets, run_id=self.run_id)
        self.host = SimpleNamespace(
            config=self.config,
            db=self.db,
            futures_paper=self.fut,
            listings=_Listings(self.rest),
            notify=_Notify(),
            rest=self.rest,
            state=SimpleNamespace(
                volume_cache={},
                sector_heat={},
                futures_pump_store={},
                hot_symbols=set(),
                futures_tech_last={},
            ),
        )
        self.open_flow = OpenFlowService(self.host)  # type: ignore[arg-type]
        self.loop = asyncio.new_event_loop()
        risk = self.config.get("scoring", {}).get("sell_risk", {}) or {}
        self.fut_risk = {
            **risk,
            **(self.config.get("trading", {}).get("futures_paper", {}).get("risk") or {}),
        }
        self._funding_ptr: dict[str, int] = defaultdict(int)
        self._tech_last: dict[str, int] = {}
        self.equity_points: list[tuple[int, float]] = []

    # ---- 开仓 ----
    def _maybe_open(self, sym: str, s: SymbolSeries, i: int, t_close_ms: int) -> None:
        cfg = self.config
        tech = cfg.get("trading", {}).get("futures_paper", {}).get("technical", {}) or {}
        qvol = s.quote_volume_24h(i)
        self.host.state.volume_cache[sym] = qvol
        if qvol < float(tech.get("min_quote_volume_24h", 5_000_000)):
            return
        if i < 1:
            return
        # 实盘按 ticker 滚动 1m/5m 涨跌幅触发；5m K 线上用「上一收盘 + 本根高低」的摆幅近似
        prev_close = s.rows[i - 1][4]
        hi = max(s.rows[i][2], prev_close)
        lo = min(s.rows[i][3], prev_close)
        swing_5m = (hi / lo - 1) * 100 if lo > 0 else 0.0
        if swing_5m < float(tech.get("min_move_pct", 1.0)):
            return
        cooldown_ms = float(tech.get("cooldown_minutes", 45)) * 60_000
        last = self._tech_last.get(sym)
        if last is not None and t_close_ms - last < cooldown_ms:
            return
        intervals = list(tech.get("intervals") or [tech.get("interval") or "1h", "4h"])
        entry_iv = str(intervals[0])
        trend_iv = str(intervals[1] if len(intervals) > 1 else intervals[0])
        limit = int(tech.get("kline_limit", 120))
        candles = [Candle.from_kline(k) for k in s.klines(i, entry_iv, limit)]
        trend_candles = (
            candles
            if trend_iv == entry_iv
            else [Candle.from_kline(k) for k in s.klines(i, trend_iv, limit)]
        )
        if len(candles) < 40:
            return
        self._tech_last[sym] = t_close_ms
        price = float(s.rows[i][4])
        intents = intents_from_technical(
            candles, cfg, symbol=sym, price=price, trend_candles=trend_candles
        )
        mtf = (cfg.get("trading") or {}).get("mtf") or {}
        if (
            bool(mtf.get("allow_htf_alone_entry", False))
            and not intents
            and trend_iv != entry_iv
            and len(trend_candles) >= 40
        ):
            intents = intents_from_technical(
                trend_candles, cfg, symbol=sym, price=price, trend_candles=trend_candles
            )
        triggers = cfg.get("trading", {}).get("futures_paper", {}).get("open_triggers", {})
        long_on = (triggers.get("long") or {}).get("enabled", True)
        short_on = (triggers.get("short") or {}).get("enabled", True)
        for intent in intents:
            if intent.side == "LONG" and not long_on:
                continue
            if intent.side == "SHORT" and not short_on:
                continue
            self.loop.run_until_complete(
                self.open_flow.open_futures_intent(
                    symbol=sym,
                    side=intent.side,
                    price=float(intent.price or price),
                    alert_type=intent.alert_type,
                    reason=intent.reason,
                    signal_time=_ms_to_dt(t_close_ms),
                    score=float(intent.score or 0),
                    size_mult=float(getattr(intent, "size_mult", 1.0) or 1.0),
                    max_hold_hours=getattr(intent, "max_hold_hours", None),
                )
            )

    # ---- 平仓 ----
    def _attach_meta(self, conn: Any, positions: list[dict[str, Any]]) -> None:
        for pos in positions:
            if "_pos_meta" not in pos:
                meta = self.db.get_runtime_state(conn, f"pos_meta:{pos['id']}")
                pos["_pos_meta"] = meta if isinstance(meta, dict) else None

    def _close(self, conn: Any, pos: dict[str, Any], hit: Any, price: float, now: datetime) -> None:
        close_pct = float(getattr(hit.sell, "close_pct", 100) or 100)
        rec = self.fut.close_position(
            conn,
            int(pos["id"]),
            price=price,
            pct=close_pct,
            signal_time=now,
            alert_type=hit.sell.alert_type,
        )
        key = getattr(hit.sell, "level_key", None)
        if rec and key and close_pct < 99.9:
            taken = set(pos.get("_partial_taken") or [])
            taken.add(str(key))
            pos["_partial_taken"] = list(taken)

    def _patrol(self, conn: Any, t_ms: int, now: datetime) -> None:
        opens = [p for p in self.fut.get_open_positions() if p["symbol"] in self.series]
        if not opens:
            return
        self._attach_meta(conn, opens)
        active: list[dict[str, Any]] = []
        bars: dict[str, int] = {}
        for pos in opens:
            i = self.series[pos["symbol"]].bar_at(t_ms)
            if i is not None:
                bars[pos["symbol"]] = i
                active.append(pos)

        # 1) K 线内最不利价位只检查硬止损：数据截至上一根，标记价取本根 low/high
        for side in ("LONG", "SHORT"):
            group = [p for p in active if str(p.get("position_side") or "LONG").upper() == side]
            if not group:
                continue
            self.rest.cursor_ms = t_ms - BAR_MS
            self.rest.mark_override = {
                p["symbol"]: float(
                    self.series[p["symbol"]].rows[bars[p["symbol"]]][3 if side == "LONG" else 2]
                )
                for p in group
            }
            hits = evaluate_futures_positions(
                positions=group,
                rest=self.rest,  # type: ignore[arg-type]
                risk=self.fut_risk,
                db=self.db,
                signal_time=now,
                config=self.config,
            )
            self.rest.mark_override = {}
            for hit in hits:
                if hit.sell.alert_type not in STOP_TYPES:
                    continue
                pos = hit.position
                bar_open = float(self.series[pos["symbol"]].rows[bars[pos["symbol"]]][1])
                fill = _stop_fill_price(
                    pos,
                    hit.sell.alert_type,
                    bar_open=bar_open,
                    config=self.config,
                    risk=self.fut_risk,
                )
                self._close(conn, pos, hit, fill, now)

        # 2) 收盘价：完整巡检（分批 / 脉冲 / 均线失效 / 移动止盈 / 超时）
        remaining = [p for p in active if p.get("status") == "open"]
        if not remaining:
            return
        self.rest.cursor_ms = t_ms
        hits = evaluate_futures_positions(
            positions=remaining,
            rest=self.rest,  # type: ignore[arg-type]
            risk=self.fut_risk,
            db=self.db,
            signal_time=now,
            config=self.config,
        )
        for hit in hits:
            self._close(conn, hit.position, hit, float(hit.mark_price), now)

    def _settle_funding(self, conn: Any, t_ms: int, now: datetime) -> None:
        if not self.fut.funding_enabled:
            return
        end = t_ms + BAR_MS
        open_syms = {p["symbol"] for p in self.fut.get_open_positions()}
        for sym, s in self.series.items():
            ptr = self._funding_ptr[sym]
            while ptr < len(s.funding) and s.funding[ptr][0] < end:
                ft, rate = s.funding[ptr]
                ptr += 1
                if ft < t_ms or sym not in open_syms:
                    continue
                self.rest.cursor_ms = t_ms
                self.fut.settle_funding(
                    conn,
                    rates={sym: rate},
                    mark_prices={sym: self.rest.price(sym)},
                    timestamp=now,
                    slot_key=str(ft),
                )
            self._funding_ptr[sym] = ptr

    def _equity(self, t_ms: int) -> float:
        self.rest.cursor_ms = t_ms
        eq = self.wallets.get("usdt_m")
        for pos in self.fut.get_open_positions():
            mark = self.rest.price(pos["symbol"])
            if mark <= 0:
                mark = float(pos["entry_price"])
            unreal = self.fut.mark_unrealized(pos, mark)["pnl_usdt"]
            eq += float(pos.get("margin_usdt") or 0) + float(unreal)
        return eq

    # ---- 主循环 ----
    def run(self) -> dict[str, Any]:
        start, end = self.dataset.eval_start_ms, self.dataset.eval_end_ms
        timeline = sorted(
            {t for s in self.series.values() for t in s.open_times if start <= t < end}
        )
        with self.db.session() as conn:
            self.wallets.init_if_needed(conn, spot_initial=0.0, futures_initial=self.initial)
        prev_level = logging.getLogger().level
        logging.getLogger().setLevel(logging.WARNING)
        try:
            for t in timeline:
                t_close = t + BAR_MS
                now = _ms_to_dt(t_close)
                with self.db.session() as conn:
                    self._settle_funding(conn, t, now)
                    self._patrol(conn, t, now)
                self.rest.cursor_ms = t
                for sym, s in self.series.items():
                    i = s.bar_at(t)
                    if i is None:
                        continue
                    if technical_opens_enabled(self.config):
                        self._maybe_open(sym, s, i, t_close)
                self.equity_points.append((t_close, self._equity(t)))
            last_t = timeline[-1] if timeline else start
            self.rest.cursor_ms = last_t
            with self.db.session() as conn:
                prices = self.rest.get_futures_prices(
                    sorted({p["symbol"] for p in self.fut.get_open_positions()})
                )
                for pos in list(self.fut.get_open_positions()):
                    px = prices.get(pos["symbol"])
                    if px:
                        self.fut.close_position(
                            conn,
                            int(pos["id"]),
                            price=px,
                            pct=100.0,
                            signal_time=_ms_to_dt(last_t + BAR_MS),
                            alert_type="FUT_BACKTEST_END",
                        )
            return self._summarize()
        finally:
            logging.getLogger().setLevel(prev_level)
            self.loop.close()

    # ---- 汇总 ----
    def _round_trips(self) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, symbol, side, price, cost_usdt, fee_usdt, alert_type, signal_time, "
                "position_id, pnl_usdt FROM trade_records WHERE run_id=? ORDER BY id",
                (self.run_id,),
            ).fetchall()
        by_pos: dict[int, dict[str, Any]] = {}
        for r in rows:
            pid = int(r["position_id"])
            side = str(r["side"])
            if side.startswith("open_"):
                by_pos[pid] = {
                    "symbol": r["symbol"],
                    "side": "LONG" if side == "open_long" else "SHORT",
                    "entry_type": r["alert_type"],
                    "entry_time": r["signal_time"],
                    "entry_price": float(r["price"]),
                    "margin_usdt": float(r["cost_usdt"]),
                    "fees_usdt": float(r["fee_usdt"] or 0),
                    "pnl_usdt": 0.0,
                    "exits": [],
                    "exit_time": None,
                }
                continue
            trip = by_pos.get(pid)
            if not trip:
                continue
            trip["pnl_usdt"] += float(r["pnl_usdt"] or 0)
            trip["fees_usdt"] += float(r["fee_usdt"] or 0)
            trip["exits"].append(r["alert_type"])
            trip["exit_time"] = r["signal_time"]
            trip["exit_price"] = float(r["price"])
        trips = []
        for pid, trip in sorted(by_pos.items()):
            if trip["exit_time"] is None:
                continue
            funding = float((self.fut._positions.get(pid) or {}).get("funding_paid_usdt") or 0)
            trip["funding_usdt"] = funding
            trip["net_pnl_usdt"] = trip["pnl_usdt"] - funding
            entry_dt = datetime.fromisoformat(trip["entry_time"])
            exit_dt = datetime.fromisoformat(trip["exit_time"])
            trip["hold_hours"] = (exit_dt - entry_dt).total_seconds() / 3600
            trip["roe_pct"] = (
                trip["net_pnl_usdt"] / trip["margin_usdt"] * 100 if trip["margin_usdt"] else 0.0
            )
            trip["exit_type"] = trip["exits"][-1] if trip["exits"] else None
            trips.append(trip)
        return trips

    def _summarize(self) -> dict[str, Any]:
        trips = self._round_trips()
        metrics = summarize_trips(trips, initial=self.initial)
        peak = self.initial
        max_dd = 0.0
        for _, eq in self.equity_points:
            peak = max(peak, eq)
            if peak > 0:
                max_dd = max(max_dd, (peak - eq) / peak * 100)
        metrics["max_drawdown_pct"] = round(max_dd, 2)
        metrics["final_equity_usdt"] = round(self.wallets.get("usdt_m"), 2)

        daily: dict[str, float] = {}
        for t_ms, eq in self.equity_points:
            day = _ms_to_dt(t_ms).astimezone(SHANGHAI).strftime("%Y-%m-%d")
            daily[day] = round(eq, 2)

        def _group(key: str) -> dict[str, dict[str, Any]]:
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for tr in trips:
                groups[str(tr[key] or "unknown")].append(tr)
            return {k: summarize_trips(v, initial=self.initial) for k, v in sorted(groups.items())}

        for tr in trips:
            tr["month"] = (
                datetime.fromisoformat(tr["entry_time"]).astimezone(SHANGHAI).strftime("%Y-%m")
            )

        compact = [_compact_trip(t) for t in trips]
        ranked = sorted(compact, key=lambda t: t["net_pnl_usdt"])
        return {
            "engine_version": ENGINE_VERSION,
            "metrics": metrics,
            "by_month": _group("month"),
            "by_entry_type": _group("entry_type"),
            "by_side": _group("side"),
            "by_exit_type": _group("exit_type"),
            "by_symbol": _group("symbol"),
            "equity_curve": [{"date": d, "equity": v} for d, v in sorted(daily.items())],
            "worst_trades": ranked[:10],
            "best_trades": list(reversed(ranked[-10:])),
            "trades_hash": trades_hash(compact),
        }


def summarize_trips(trips: list[dict[str, Any]], *, initial: float) -> dict[str, Any]:
    n = len(trips)
    wins = [t["net_pnl_usdt"] for t in trips if t["net_pnl_usdt"] > 0]
    losses = [t["net_pnl_usdt"] for t in trips if t["net_pnl_usdt"] <= 0]
    net = sum(t["net_pnl_usdt"] for t in trips)
    gross_win = sum(wins)
    gross_loss = sum(losses)
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / n * 100, 2) if n else 0.0,
        "net_pnl_usdt": round(net, 2),
        "return_pct": round(net / initial * 100, 2) if initial else 0.0,
        "profit_factor": round(gross_win / abs(gross_loss), 3) if gross_loss else None,
        "avg_win_usdt": round(gross_win / len(wins), 2) if wins else 0.0,
        "avg_loss_usdt": round(gross_loss / len(losses), 2) if losses else 0.0,
        "fees_usdt": round(sum(t["fees_usdt"] for t in trips), 2),
        "funding_usdt": round(sum(t.get("funding_usdt", 0.0) for t in trips), 2),
        "avg_hold_hours": round(sum(t["hold_hours"] for t in trips) / n, 2) if n else 0.0,
    }


def _compact_trip(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "symbol": t["symbol"],
        "side": t["side"],
        "entry_type": t["entry_type"],
        "exit_type": t["exit_type"],
        "entry_time": t["entry_time"],
        "exit_time": t["exit_time"],
        "entry_price": round(float(t["entry_price"]), 8),
        "exit_price": round(float(t.get("exit_price") or 0), 8),
        "net_pnl_usdt": round(float(t["net_pnl_usdt"]), 4),
        "roe_pct": round(float(t["roe_pct"]), 2),
        "hold_hours": round(float(t["hold_hours"]), 2),
    }


def trades_hash(compact: list[dict[str, Any]]) -> str:
    canon = json.dumps(
        [
            [
                t["symbol"],
                t["side"],
                t["entry_type"],
                t["entry_time"],
                round(t["entry_price"], 6),
                t["exit_time"],
                round(t["net_pnl_usdt"], 2),
            ]
            for t in compact
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def run_replay(
    dataset: Dataset,
    *,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    replay = StrategyReplay(dataset, config=config)
    return replay.run()
