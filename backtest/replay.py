"""门禁回测：逐分钟回放历史行情，直接调用实盘的合约开仓与巡检代码。

覆盖路径（与 monitor 共用同一份代码）：
- 开仓：``OpenFlowService.maybe_open_futures_technical``（配置的入场/趋势周期 + 急跌急拉 scalp）
- 开仓：波动分钟上按实盘 ``ScoringEngine`` + 当前发现周期泵阈值重建 ``PUMP_USDT_M``，再走
  ``emit_futures_from_alert``（跟多）与 ``maybe_open_short_exhaustion``（打分跟空 / 衰竭空）
- 平仓：``evaluate_futures_positions``（ROE 止损、保本、分批、脉冲、均线失效、移动止盈、超时）
- 执行：``PaperFuturesExecutor``（名义区间、槽位替换、手续费、资金费）

未覆盖：新币上线 / Upbit 公告事件、现货 pump（无对应历史事件归档）。
"""

from __future__ import annotations

import asyncio
import bisect
import copy
import hashlib
import heapq
import json
import logging
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import numpy as np
import yaml

from analysis.db import Database
from analysis.trip_metrics import summarize_trips
from backtest.dataset import ROOT, Dataset, SymbolData
from core.alert_intervals import buy_alert_kline_interval, interval_minutes_for
from core.futures_patrol import evaluate_futures_positions
from core.futures_signals import note_pump_for_short, short_pump_track_enabled, technical_opens_enabled
from core.models import AlertLevel, Candle, Market
from core.profit_management import effective_stop_loss_pct
from core.pump_detector import compute_pump_metrics, has_pump_trigger
from core.symbol_universe import ordinary_signal_symbol_allowed
from core.scoring.engine import ScoringEngine
from live.services.open_flow import OpenFlowService
from trading.futures_fees import futures_fee_rate
from trading.futures_paper import PaperFuturesExecutor
from trading.wallets import DualWalletLedger

logger = logging.getLogger(__name__)

# 模拟器语义（撮合、止损、告警重建、样本外）变化时递增；会触发「基线重建」
ENGINE_VERSION = 4

BAR_MS = 60_000
STOP_TYPES = {"FUT_STOP_LOSS", "FUT_BREAKEVEN_STOP"}
SHANGHAI = timezone(timedelta(hours=8))
INTERVAL_MIN = {
    "1m": 1,
    "3m": 3,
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


class SymbolSeries:
    """按分钟收盘游标提供行情；当前高周期 K 线只能合并至游标。"""

    def __init__(self, data: SymbolData) -> None:
        self.symbol = data.symbol
        self.rows = (
            data.candles if isinstance(data.candles, np.ndarray)
            else np.asarray([_raw(c) for c in data.candles], dtype=np.float64)
        )
        self.open_times = self.rows[:, 0].astype(np.int64)
        self.funding = data.funding
        self._qv_prefix = np.cumsum(self.rows[:, 7])
        self._agg: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def index_at(self, t_ms: int) -> int | None:
        i = bisect.bisect_right(self.open_times, t_ms) - 1
        return i if i >= 0 else None

    def bar_at(self, t_ms: int) -> int | None:
        i = self.index_at(t_ms)
        if i is None or self.open_times[i] != t_ms:
            return None
        return i

    def quote_volume_24h(self, i: int) -> float:
        lo = self.open_times.searchsorted(self.open_times[i] - 1440 * BAR_MS, side="right")
        return float(self._qv_prefix[i] - (self._qv_prefix[lo - 1] if lo else 0))

    def candidates(self, start: int, end: int, min_move: float) -> Iterator[tuple[int, str, int, float, float]]:
        """无热点豁免的回放只把达标分钟送入实盘入口。缺失的窗口不跨缺口按行数凑齐。"""
        prices = self.rows[:, 4]

        def change(n: int) -> np.ndarray:
            out = np.zeros(len(prices))
            valid = self.open_times[n:] - self.open_times[:-n] == n * BAR_MS
            np.divide(prices[n:] - prices[:-n], prices[:-n], out=out[n:], where=valid & (prices[:-n] > 0))
            return out * 100

        one, five = change(1), change(5)
        idx = np.flatnonzero(
            (self.open_times >= start) & (self.open_times < end)
            & ((np.abs(one) >= min_move) | (np.abs(five) >= min_move))
        )
        # 归并多个币种时不为每个币常驻两列全量涨跌幅。
        moves = np.column_stack((one[idx], five[idx]))
        del one, five
        for i, (chg1, chg5) in zip(idx, moves):
            yield int(self.open_times[i]), self.symbol, int(i), float(chg1), float(chg5)

    def _aggregated(self, minutes: int) -> tuple[np.ndarray, np.ndarray]:
        if minutes in self._agg:
            return self._agg[minutes]
        ms = minutes * BAR_MS
        starts = np.r_[0, np.flatnonzero(np.diff(self.open_times // ms)) + 1]
        full = np.empty((len(starts), 11))
        full[:, 0] = self.open_times[starts] // ms * ms
        full[:, 1] = self.rows[starts, 1]
        full[:, 2] = np.maximum.reduceat(self.rows[:, 2], starts)
        full[:, 3] = np.minimum.reduceat(self.rows[:, 3], starts)
        full[:, 4] = self.rows[np.r_[starts[1:], len(self.rows)] - 1, 4]
        full[:, 6] = full[:, 0] + ms - 1
        for col in (5, 7, 8, 9, 10):
            full[:, col] = np.add.reduceat(self.rows[:, col], starts)
        self._agg[minutes] = full, starts
        return self._agg[minutes]

    def klines(self, i: int, interval: str, limit: int) -> list[list[Any]]:
        minutes = INTERVAL_MIN[interval]
        if minutes == 1:
            return self.rows[max(0, i + 1 - limit) : i + 1].tolist()
        full, starts = self._aggregated(minutes)
        b = starts.searchsorted(i, side="right") - 1
        history = full[max(0, b - limit + 1) : b].tolist()
        partial = self.rows[starts[b] : i + 1]
        forming = partial[0].copy()
        forming[0] = full[b, 0]
        forming[2] = partial[:, 2].max()
        forming[3] = partial[:, 3].min()
        forming[4] = partial[-1, 4]
        forming[6] = full[b, 6]
        for col in (5, 7, 8, 9, 10):
            forming[col] = partial[:, col].sum()
        return history + [forming.tolist()]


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
    fut["funding_enabled"] = bool(sim.get("funding", True))
    # 热点板块轮动依赖实时全市场涨幅，回放里不可得
    pm = cfg["trading"].setdefault("profit_management", {})
    pm.setdefault("sector_rotation", {})["enabled"] = False
    # 合成泵峰没有评分引擎；若开启，去掉打分跟空，只保留幅度衰竭。
    if bool(sim.get("synthetic_pump", False)):
        short = fut.setdefault("open_triggers", {}).setdefault("short", {})
        modes = [m for m in (short.get("modes") or []) if m != "alert_follow"]
        if "exhaustion" not in modes:
            modes.append("exhaustion")
        short["modes"] = modes
        short["exhaustion_require_min_score"] = False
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
        if dataset.spec["dataset"].get("interval", "1m") != "1m":
            raise ValueError("回测引擎 v2 要求 1m 原始 K 线")
        self.series = self._series_for(dataset.symbols)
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
                futures_long_pullback_store={},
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
        self.move_candidates = 0
        self.technical_evaluations = 0
        self.alert_candidates = 0
        self.alerts_emitted = 0
        self.synthetic_pumps = 0
        self.exhaustion_evaluations = 0
        self.replay_alerts = bool(self.sim.get("replay_alerts", True))
        self.synthetic_pump = bool(self.sim.get("synthetic_pump", False))
        self.synthetic_pump_move_pct = float(self.sim.get("synthetic_pump_move_pct", 12))
        self.synthetic_pump_base_score = float(self.sim.get("synthetic_pump_base_score", 80))
        self.alert_interval = buy_alert_kline_interval(self.config)
        self.alert_iv_min = interval_minutes_for(self.alert_interval)
        self.scoring = ScoringEngine(self.config)
        self.scoring.set_pump_config(self.config.get("pump", {}))
        self.alert_cooldown_min = float((self.config.get("alerts") or {}).get("cooldown_minutes", 30))
        self._alert_last: dict[str, datetime] = {}
        self.equity_points: list[tuple[int, float]] = []

    def _series_for(self, symbols: dict[str, Any]) -> dict[str, SymbolSeries]:
        """回放与实盘同一份普通信号名单；名单为空时仍评估数据集里的全部合约。"""
        return {
            s: SymbolSeries(d)
            for s, d in sorted(symbols.items())
            if len(d.candles) and ordinary_signal_symbol_allowed(self.config, s)
        }

    # ---- 开仓 ----
    def _note_synthetic_pump(self, sym: str, price: float, chg5: float, now: datetime) -> None:
        """可选：无评分时的合成泵峰（默认关）。"""
        if not self.synthetic_pump or not short_pump_track_enabled(self.config):
            return
        if chg5 < self.synthetic_pump_move_pct or price <= 0:
            return
        score = min(
            95.0,
            self.synthetic_pump_base_score + (chg5 - self.synthetic_pump_move_pct) * 1.2,
        )
        before = self.host.state.futures_pump_store.get(sym)
        note_pump_for_short(
            self.host.state.futures_pump_store,
            symbol=sym,
            price=price,
            score=score,
            signal_time=now,
            alert_type="PUMP_USDT_M",
            config=self.config,
        )
        after = self.host.state.futures_pump_store.get(sym)
        if after and after is not before:
            self.synthetic_pumps += 1

    def _maybe_alert(self, sym: str, i: int, price: float, qvol: float, now: datetime) -> None:
        """用与实盘相同的泵阈值 + ScoringEngine，在波动分钟上重建合约告警。"""
        if not self.replay_alerts:
            return
        last = self._alert_last.get(sym)
        if last and (now - last).total_seconds() < self.alert_cooldown_min * 60:
            return
        series = self.series[sym]
        raw = series.klines(i, self.alert_interval, 72)
        if len(raw) < 20:
            return
        candles = [Candle.from_kline(k) for k in raw]
        metrics = compute_pump_metrics(
            candles, Market.USDT_M, self.config.get("pump", {}), self.alert_iv_min
        )
        metrics.quote_volume_24h = qvol
        self.alert_candidates += 1
        if not has_pump_trigger(metrics):
            return
        score = self.scoring.score_buy(
            candles, metrics, Market.USDT_M, alert_type="PUMP_USDT_M"
        )
        score.details["change_1h_pct"] = float(getattr(metrics, "change_1h_pct", 0) or 0)
        score.details["kline_interval"] = self.alert_interval
        level = AlertLevel(self.scoring.level_from_score(score))
        # 与实盘 open_triggers.long.alert_levels 对齐：默认只要 A/S
        long_levels = set(
            (self.config.get("trading") or {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("long", {})
            .get("alert_levels")
            or ["A", "S"]
        )
        # 泵峰跟踪仍需一定分数；过低的 C 级不记峰、不开仓
        min_pump = float(
            (self.config.get("trading") or {})
            .get("futures_paper", {})
            .get("open_triggers", {})
            .get("short", {})
            .get("min_pump_score", 55)
        )
        if score.total < min_pump and level.value not in long_levels:
            return
        self._alert_last[sym] = now
        self.alerts_emitted += 1
        with self.db.session() as conn:
            self.loop.run_until_complete(
                self.open_flow.emit_futures_from_alert(
                    conn,
                    symbol=sym,
                    market=Market.USDT_M,
                    alert_type="PUMP_USDT_M",
                    level=level,
                    score=score,
                    price=price,
                    signal_time=now,
                    alert_id=None,
                    exchange="binance",
                )
            )

    def _maybe_exhaustion(self, sym: str, price: float, now: datetime) -> None:
        if sym not in self.host.state.futures_pump_store:
            return
        self.exhaustion_evaluations += 1
        self.loop.run_until_complete(
            self.open_flow.maybe_open_short_exhaustion(sym, price, signal_time=now)
        )

    def _maybe_long_pullback(self, sym: str, price: float, now: datetime) -> None:
        if sym not in self.host.state.futures_long_pullback_store:
            return
        self.loop.run_until_complete(
            self.open_flow.maybe_open_long_pullback(sym, price, signal_time=now)
        )

    def _maybe_open(self, sym: str, i: int, chg1: float, chg5: float, now: datetime) -> None:
        series = self.series[sym]
        qvol = series.quote_volume_24h(i)
        price = float(series.rows[i, 4])
        self.host.state.volume_cache[sym] = qvol
        self.move_candidates += 1
        self._note_synthetic_pump(sym, price, chg5, now)
        self._maybe_alert(sym, i, price, qvol, now)
        self._maybe_long_pullback(sym, price, now)
        self.loop.run_until_complete(
            self.open_flow.maybe_open_futures_technical(
                sym,
                price,
                quote_volume_24h=qvol,
                change_1m_pct=chg1,
                change_5m_pct=chg5,
                signal_time=now,
            )
        )
        if self.host.state.futures_tech_last.get(sym) == now:
            self.technical_evaluations += 1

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

    def _settle_funding(self, conn: Any, t_ms: int) -> None:
        if not self.fut.funding_enabled:
            return
        end = t_ms + BAR_MS
        for sym in sorted({p["symbol"] for p in self.fut.get_open_positions()}):
            s = self.series[sym]
            ptr = bisect.bisect_left(s.funding, (t_ms,))
            while ptr < len(s.funding) and s.funding[ptr][0] < end:
                ft, rate = s.funding[ptr]
                ptr += 1
                # 结算发生在分钟内，不能使用该分钟尚未形成的收盘价。
                i = s.bar_at(t_ms)
                self.rest.cursor_ms = t_ms - BAR_MS
                mark = float(s.rows[i, 1]) if i is not None else self.rest.price(sym)
                self.fut.settle_funding(
                    conn,
                    rates={sym: rate},
                    mark_prices={sym: mark},
                    timestamp=_ms_to_dt(ft),
                    slot_key=str(ft),
                )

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
    def _run_window(self, start: int, end: int) -> None:
        tech = self.config["trading"]["futures_paper"].get("technical") or {}
        min_move = float(tech.get("min_move_pct", 1.0))
        # 时间相同按币种排序，保持共享资金、槽位和冷却的处理顺序确定。
        candidates = heapq.merge(*(s.candidates(start, end, min_move) for s in self.series.values()))
        candidate = next(candidates, None) if technical_opens_enabled(self.config) else None
        active = bool(self.fut.get_open_positions())
        for t in range(start, end, BAR_MS):
            t_close = t + BAR_MS
            tracked = bool(self.host.state.futures_pump_store)
            if not active and not tracked and (candidate is None or candidate[0] != t):
                self.equity_points.append((t_close, self.wallets.get("usdt_m")))
                continue
            now = _ms_to_dt(t_close)
            if active:
                with self.db.session() as conn:
                    self._settle_funding(conn, t)
                    self._patrol(conn, t, now)
            self.rest.cursor_ms = t
            while candidate is not None and candidate[0] == t:
                _, sym, i, chg1, chg5 = candidate
                self._maybe_open(sym, i, chg1, chg5, now)
                candidate = next(candidates, None)
            # 非波动分钟也推进已跟踪泵峰的回撤检查（对齐实盘 ticker 巡检）
            if self.host.state.futures_pump_store:
                for sym in sorted(self.host.state.futures_pump_store):
                    series = self.series.get(sym)
                    if not series:
                        continue
                    i = series.bar_at(t)
                    if i is None:
                        continue
                    self._maybe_exhaustion(sym, float(series.rows[i, 4]), now)
            active = bool(self.fut.get_open_positions())
            self.equity_points.append((t_close, self._equity(t)))

    def run(self) -> dict[str, Any]:
        with self.db.session() as conn:
            self.wallets.init_if_needed(conn, spot_initial=0.0, futures_initial=self.initial)
        prev_level = logging.getLogger().level
        logging.getLogger().setLevel(logging.WARNING)
        try:
            # 只换行情，不重建账户、冷却、熔断或仓位；仅在整个考核期结束时清仓。
            for start, end, symbols in self.dataset.windows():
                if self.dataset.archives:
                    self.series.clear()
                    self.series.update(self._series_for(symbols))
                self._run_window(start, end)
            end = self.dataset.eval_end_ms
            self.rest.cursor_ms = end - BAR_MS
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
                            signal_time=_ms_to_dt(end),
                            alert_type="FUT_BACKTEST_END",
                        )
            self.equity_points.append((end, self.wallets.get("usdt_m")))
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

        holdout = set(self.dataset.spec.get("dataset", {}).get("holdout_months") or [])
        is_trips = [t for t in trips if t["month"] not in holdout]
        oos_trips = [t for t in trips if t["month"] in holdout]
        metrics_is = summarize_trips(is_trips, initial=self.initial) if holdout else metrics
        metrics_oos = summarize_trips(oos_trips, initial=self.initial) if holdout else None
        if holdout:
            # 最大回撤仍用全样本权益曲线；样本内外净盈亏分开报告
            metrics_is = {**metrics_is, "max_drawdown_pct": metrics["max_drawdown_pct"]}
            metrics_is["final_equity_usdt"] = metrics["final_equity_usdt"]

        compact = [_compact_trip(t) for t in trips]
        ranked = sorted(compact, key=lambda t: t["net_pnl_usdt"])
        return {
            "engine_version": ENGINE_VERSION,
            "diagnostics": {
                "move_candidates": self.move_candidates,
                "technical_evaluations": self.technical_evaluations,
                "alert_candidates": self.alert_candidates,
                "alerts_emitted": self.alerts_emitted,
                "synthetic_pumps": self.synthetic_pumps,
                "exhaustion_evaluations": self.exhaustion_evaluations,
                "holdout_months": sorted(holdout),
                "missing_funding_archives": sorted(
                    name for name, digest in self.dataset.checksums.items() if digest == "missing"
                ),
            },
            "metrics": metrics,
            "metrics_is": metrics_is,
            "metrics_oos": metrics_oos,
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
