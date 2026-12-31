#!/usr/bin/env python3
"""策略回测门禁：K 线切片、止损成交价、资金费、门禁判定（合成数据，不联网）。"""

from __future__ import annotations

import copy
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.dataset import Dataset, SymbolData, _parse_klines, spec_hash  # noqa: E402
from backtest.gate import check_oos, cmd_check, evaluate  # noqa: E402
from backtest.replay import (  # noqa: E402
    BAR_MS,
    StrategyReplay,
    SymbolSeries,
    _stop_fill_price,
    load_strategy_config,
)
from core.futures_signals import FuturesOpenIntent  # noqa: E402
from core.futures_strategy import TechnicalEvaluation, _side_ready  # noqa: E402
from core.models import Candle  # noqa: E402
from core.rolling_window import RollingWindow  # noqa: E402

T0 = 1_780_272_000_000  # 2026-06-01 00:00 UTC，整 4h 对齐


def _candles(n: int, *, start: int = T0, base: float = 100.0, step: float = 0.0) -> list[Candle]:
    out = []
    for i in range(n):
        o = base + step * i
        c = o + step
        out.append(
            Candle(
                open_time=start + i * BAR_MS,
                open=o,
                high=max(o, c) + 0.5,
                low=min(o, c) - 0.5,
                close=c,
                volume=10.0,
                close_time=start + (i + 1) * BAR_MS - 1,
                quote_volume=1_000_000.0,
                trades=5,
                taker_buy_volume=5.0,
                taker_buy_quote_volume=500_000.0,
            )
        )
    return out


SPEC = {
    "dataset": {
        "months": ["2026-05", "2026-06"],
        "holdout_months": ["2026-06"],
        "symbols": ["TESTUSDT"],
        "interval": "1m",
    },
    "simulation": {
        "initial_balance_usdt": 2000,
        "slippage_bps": 5,
        "funding": True,
        "replay_alerts": False,
        "synthetic_pump": False,
    },
    "gate": {
        "require_net_pnl_increase": True,
        "require_win_rate_increase": False,
        "min_trades": 3,
        "oos": {"min_trades": 1, "min_net_pnl_usdt": -40, "min_win_rate": 0},
    },
}


def _dataset(candles: list[Candle], funding: list[tuple[int, float]] | None = None) -> Dataset:
    return Dataset(
        spec=SPEC,
        symbols={"TESTUSDT": SymbolData("TESTUSDT", candles, funding or [])},
        checksums={"x": "y"},
        eval_start_ms=candles[0].open_time,
        eval_end_ms=candles[-1].close_time + 1,
    )


def test_minute_archive() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.zip"
        for header in ("", "open_time,open,high,low,close,volume,close_time,quote_volume,count,buy,quote,ignore\n"):
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("test.csv", header + f"{T0},100,101,99,100,10,{T0+59999},1000000,5,5,500000,0\n")
            rows = _parse_klines(path)
            assert rows.shape == (1, 11)
            assert Candle.from_kline(rows[0]).open_time == T0


def test_forming_hour_candle() -> None:
    candles = _candles(300, step=1.0)
    candles[63].high = 9000  # 尚不可见
    s = SymbolSeries(SymbolData("TESTUSDT", candles))
    rows = s.klines(62, "1h", 10)
    assert len(rows) == 2
    first, forming = rows
    assert first[0] == T0 and first[1] == 100.0 and first[4] == 160.0
    assert forming[0] == T0 + 60 * BAR_MS
    assert forming[1] == 160.0 and forming[4] == 163.0
    assert forming[5] == 30.0
    for interval in ("1m", "5m", "15m", "1h", "4h"):
        assert s.klines(62, interval, 1)[0][2] == 163.5
        assert s.klines(63, interval, 1)[0][2] == 9000
    assert s.klines(119, "1h", 1)[0][5] == 600
    assert s.klines(120, "1h", 2)[0][2] == 9000


def test_minute_trigger_matches_ticker_samples() -> None:
    cs = _candles(1447)
    cs[1440].high, cs[1440].low = 120, 80  # 影线不代表收盘时滚动涨跌
    prices = [100, 101, 102, 103, 104, 105, 100]
    for bar, price in zip(cs[1440:], prices):
        bar.close = price
    s = SymbolSeries(SymbolData("TESTUSDT", cs))
    assert s.quote_volume_24h(1446) == 1440 * 1_000_000
    start, end = cs[1440].open_time, cs[-1].close_time + 1
    candidates = list(s.candidates(start, end, 2.0))
    window = RollingWindow("TESTUSDT")
    expected = []
    for i, bar in enumerate(cs):
        window.update(bar.close, 0, datetime.fromtimestamp((bar.close_time + 1) / 1000, timezone.utc))
        one, five = window.change_pct(60), window.change_pct(300)
        if bar.open_time >= start and max(abs(one), abs(five)) >= 2:
            expected.append((bar.open_time, window.symbol, i, one, five))
    assert candidates == expected
    assert candidates[0][2] == 1442 and candidates[-1][3] < -2
    # 数据缺口不能拿两分钟前的收盘价充当一分钟前。
    gap = SymbolSeries(SymbolData("TESTUSDT", [cs[1440], cs[1442]]))
    assert not list(gap.candidates(start, end, 2.0))


def test_live_entry_and_historical_clock() -> None:
    cs = _candles(2600)
    for i in (2400, 2401, 2490):
        cs[i].close = 103
    ds = _dataset(cs)
    ds.eval_start_ms = cs[2400].open_time
    ds.eval_end_ms = cs[2490].close_time + 1
    cfg = {"trading": {"futures_paper": {"technical": {
        "min_move_pct": 2, "cooldown_minutes": 90, "min_quote_volume_24h": 1,
    }}}}
    rp = StrategyReplay(ds, config=cfg)
    with patch("live.services.open_flow.intents_from_technical", return_value=[]) as intents:
        res = rp.run()
    assert res["diagnostics"]["technical_evaluations"] == 2
    assert intents.call_count == 2
    assert intents.call_args.args[0][-1].close == 103
    assert rp.host.state.futures_tech_last["TESTUSDT"].timestamp() * 1000 == ds.eval_end_ms


def test_window_boundary_keeps_state() -> None:
    # 5 月最后一分钟开仓，6 月第一分钟跳空止损。跨段不能强平、重复开仓或漏记资金费。
    sym = "TESTUSDT"
    before = _candles(2400, start=T0 - 2400 * BAR_MS)
    before[-1].close = before[-1].high = 103
    after = _candles(1, base=95)
    ds = _dataset(before + after, [(T0 + 1, 0.001)])
    ds.spec = copy.deepcopy(SPEC)
    ds.spec["dataset"]["months"] = ["2026-03", "2026-04", "2026-05", "2026-06"]
    ds.archives = {sym: {"2026-05": Path("may"), "2026-06": Path("june")}}
    ds.symbols[sym].candles = []
    rows = [SymbolSeries(SymbolData(sym, bars)).rows for bars in (before, after)]
    cfg = {"trading": {
        "futures_paper": {
            "technical": {"min_move_pct": 2, "cooldown_minutes": 90},
            "risk": {"stop_loss_pct": 1},
        },
        "profit_management": {"sector_rotation": {"enabled": False}},
    }}
    intent = FuturesOpenIntent(sym, "LONG", "test", "FUT_TECH_LONG", score=90)
    with (
        patch("backtest.dataset._parse_klines", side_effect=rows),
        patch("live.services.open_flow.intents_from_technical", return_value=[intent]) as intents,
    ):
        result = StrategyReplay(ds, config=cfg).run()
    assert intents.call_count == 1
    assert result["diagnostics"]["move_candidates"] == 2
    assert result["metrics"]["trades"] == 1 and result["metrics"]["funding_usdt"] > 0
    trip = result["worst_trades"][0]
    assert trip["entry_price"] == 103 and trip["exit_price"] == 95
    assert trip["exit_type"] == "FUT_STOP_LOSS"


def test_stop_fill_price() -> None:
    cfg = load_strategy_config()
    risk = {"stop_loss_pct": 5}
    pos = {"position_side": "LONG", "entry_price": 100.0, "leverage": 5}
    # ROE 5% / 5x = 价格 1%
    assert abs(_stop_fill_price(pos, "FUT_STOP_LOSS", bar_open=100.0, config=cfg, risk=risk) - 99.0) < 1e-9
    # 跳空低开越过止损线：按开盘价成交
    assert _stop_fill_price(pos, "FUT_STOP_LOSS", bar_open=98.0, config=cfg, risk=risk) == 98.0
    short = {"position_side": "SHORT", "entry_price": 100.0, "leverage": 5}
    assert abs(_stop_fill_price(short, "FUT_STOP_LOSS", bar_open=100.0, config=cfg, risk=risk) - 101.0) < 1e-9
    assert _stop_fill_price(short, "FUT_STOP_LOSS", bar_open=102.0, config=cfg, risk=risk) == 102.0


def test_funding_settles_open_position() -> None:
    cs = _candles(24)
    cs[6].close = 120  # 结算时尚不可见
    ft = T0 + 6 * BAR_MS + 1
    rp = StrategyReplay(_dataset(cs, [(ft, 0.001)]), config={"filters": {"usdt_m": {"include_symbols": []}}})
    with rp.db.session() as conn:
        rp.wallets.init_if_needed(conn, spot_initial=0.0, futures_initial=rp.initial)
        rp.fut.open_position(conn, symbol="TESTUSDT", side="LONG", price=100.0, margin_usdt=100.0)
    before = rp.wallets.get("usdt_m")
    with rp.db.session() as conn:
        rp._settle_funding(conn, T0 + 5 * BAR_MS)
        assert rp.wallets.get("usdt_m") == before
        rp._settle_funding(conn, T0 + 6 * BAR_MS)
    paid = before - rp.wallets.get("usdt_m")
    # 名义 500U × 0.1% = 0.5U，多头支付
    assert abs(paid - 0.5) < 1e-6, paid
    rp.loop.close()


def test_replay_runs_end_to_end() -> None:
    cs = _candles(600, step=0.01)
    res = StrategyReplay(_dataset(cs), config={"filters": {"usdt_m": {"include_symbols": []}}}).run()
    m = res["metrics"]
    assert m["trades"] == 0 and m["final_equity_usdt"] == 2000.0
    assert res["engine_version"] >= 1 and len(res["trades_hash"]) == 16
    assert res["equity_curve"]


def _record(metrics: dict, trades_hash: str, *, engine: int = 1, spec: dict | None = None) -> dict:
    return {
        "id": "base",
        "spec_hash": spec_hash(spec or SPEC),
        "result": {"metrics": metrics, "trades_hash": trades_hash, "engine_version": engine},
    }


def _result(metrics: dict, trades_hash: str, engine: int = 1) -> dict:
    return {"metrics": metrics, "trades_hash": trades_hash, "engine_version": engine}


BASE_M = {"trades": 20, "win_rate": 30.0, "net_pnl_usdt": -29.0, "max_drawdown_pct": 1.7, "profit_factor": 0.3}


def test_gate_verdicts() -> None:
    base = _record(BASE_M, "aaa")
    assert evaluate(_result(BASE_M, "aaa"), None, SPEC)["status"] == "bootstrap"
    assert evaluate(_result(BASE_M, "aaa"), base, SPEC)["status"] == "unchanged"

    better = {**BASE_M, "net_pnl_usdt": 10.0, "win_rate": 35.0}
    assert evaluate(_result(better, "bbb"), base, SPEC)["status"] == "improved"

    same_wr_more_pnl = {**BASE_M, "net_pnl_usdt": 5.0}
    assert evaluate(_result(same_wr_more_pnl, "bbb"), base, SPEC)["status"] == "improved"

    lower_wr = {**BASE_M, "net_pnl_usdt": 50.0, "win_rate": 25.0}
    v = evaluate(_result(lower_wr, "bbb"), base, SPEC)
    assert v["status"] == "rejected" and any("胜率" in r and "下降" in r for r in v["reasons"])

    less_pnl = {**BASE_M, "net_pnl_usdt": -40.0, "win_rate": 50.0}
    assert evaluate(_result(less_pnl, "bbb"), base, SPEC)["status"] == "rejected"

    few = {**BASE_M, "trades": 2, "net_pnl_usdt": 100.0, "win_rate": 100.0}
    v = evaluate(_result(few, "bbb"), base, SPEC)
    assert v["status"] == "rejected" and any("样本不足" in r for r in v["reasons"])

    strict = copy.deepcopy(SPEC)
    strict["gate"]["require_win_rate_increase"] = True
    base_strict = _record(BASE_M, "aaa", spec=strict)
    assert evaluate(_result(same_wr_more_pnl, "bbb"), base_strict, strict)["status"] == "rejected"


def test_short_confluence_threshold() -> None:
    tech = {"min_confluence": 4, "min_confluence_short": 5, "min_signal_count": 3, "min_signal_count_short": 4,
            "require_ma_and_pattern": False}
    from core.futures_strategy import ConfluenceHit
    hits = [ConfluenceHit("ma", "跌破MA25", 1.5) for _ in range(3)]
    ev = TechnicalEvaluation(short_hits=hits, short_score=4.5)
    assert not _side_ready(ev, "SHORT", tech)
    ev.short_score = 5.0
    ev.short_hits = hits + [ConfluenceHit("pattern", "shooting_star", 1.0)]
    assert _side_ready(ev, "SHORT", tech)


def test_replay_alerts_uses_scoring_engine() -> None:
    # 评分需要 >=20 根 4h 线；泵段前至少预留 20*240 分钟
    cs = _candles(5500, base=100, step=0.0)
    pump0 = 5000
    for i in range(pump0, pump0 + 100):
        cs[i].close = 100 + (i - pump0) * 0.8
        cs[i].high = cs[i].close + 1
        cs[i].open = cs[i].close - 0.5
        cs[i].quote_volume = 5_000_000
    ds = _dataset(cs)
    ds.spec = copy.deepcopy(SPEC)
    ds.spec["simulation"]["replay_alerts"] = True
    ds.eval_start_ms = cs[pump0].open_time
    ds.eval_end_ms = cs[pump0 + 150].close_time + 1
    cfg = load_strategy_config()
    cfg.setdefault("filters", {}).setdefault("usdt_m", {})["include_symbols"] = []
    cfg["trading"]["futures_paper"]["technical"].update(
        enabled=True, min_move_pct=2, cooldown_minutes=1, min_quote_volume_24h=1
    )
    cfg["trading"]["futures_paper"]["open_triggers"]["long"]["min_score"] = 50
    cfg["trading"]["futures_paper"]["open_triggers"]["short"]["min_pump_score"] = 40
    cfg["scoring"]["alert_min_score"] = 40
    cfg["scoring"]["strong_alert_min_score"] = 50
    cfg["alerts"]["cooldown_minutes"] = 1
    with patch("live.services.open_flow.intents_from_technical", return_value=[]):
        rp = StrategyReplay(ds, config=cfg)
        res = rp.run()
    assert rp.move_candidates >= 1 and rp.alert_candidates >= 1
    assert "alerts_emitted" in res["diagnostics"]

def test_synthetic_pump_and_oos_split() -> None:
    cs = _candles(30, base=100)
    # 第 10 根制造 +13% 的 5 分钟涨幅，合成泵峰；其后回撤触发衰竭评估
    for i, px in enumerate([100, 102, 104, 106, 108, 113]):
        cs[5 + i].close = px
        cs[5 + i].high = px
    for i in range(12, 20):
        cs[i].close = 96
        cs[i].low = 95
    ds = _dataset(cs)
    ds.spec = copy.deepcopy(SPEC)
    ds.spec["simulation"]["synthetic_pump"] = True
    ds.spec["simulation"]["synthetic_pump_move_pct"] = 12
    cfg = {
        "trading": {
            "futures_paper": {
                "technical": {"min_move_pct": 2, "cooldown_minutes": 90, "min_quote_volume_24h": 1},
                "open_triggers": {
                    "long": {"enabled": False, "modes": []},
                    "short": {
                        "enabled": True,
                        "modes": ["alert_follow", "exhaustion"],
                        "pullback_pct": 5,
                        "min_pump_score": 50,
                        "pump_lookback_hours": 12,
                        "exhaustion_require_min_score": False,
                    },
                },
                "risk": {"stop_loss_pct": 8},
            },
            "scalp_reversal": {"enabled": False},
            "profit_management": {"sector_rotation": {"enabled": False}},
            "mtf": {"enabled": False},
        }
    }
    with patch("live.services.open_flow.intents_from_technical", return_value=[]):
        rp = StrategyReplay(ds, config=cfg)
        res = rp.run()
    assert rp.synthetic_pumps >= 1
    assert res["diagnostics"]["exhaustion_evaluations"] >= 1
    assert res["metrics_oos"] is not None
    # 开仓月按上海时区；合成数据落在 2026-06，应计入样本外
    assert res["metrics"]["trades"] == res["metrics_oos"]["trades"]
    # 合成分场景下应去掉 alert_follow，避免打分跟空滥开
    assert "alert_follow" not in (
        rp.config["trading"]["futures_paper"]["open_triggers"]["short"]["modes"]
    )


def test_gate_oos_floor() -> None:
    result = {
        **_result(BASE_M, "aaa"),
        "metrics_is": BASE_M,
        "metrics_oos": {"trades": 0, "win_rate": 0, "net_pnl_usdt": -100},
        "diagnostics": {"holdout_months": ["2026-06"]},
    }
    assert check_oos(result, SPEC["gate"])
    base = _record(BASE_M, "aaa")
    better = {**BASE_M, "net_pnl_usdt": 10.0, "win_rate": 35.0}
    bad = {
        **_result(better, "bbb"),
        "metrics_is": better,
        "metrics_oos": {"trades": 0, "win_rate": 0.0, "net_pnl_usdt": 0.0},
        "diagnostics": {"holdout_months": ["2026-06"]},
    }
    v = evaluate(bad, base, SPEC)
    assert v["status"] == "rejected" and any("样本外" in r for r in v["reasons"])


def test_gate_rebaseline() -> None:
    other = copy.deepcopy(SPEC)
    other["simulation"]["slippage_bps"] = 10
    base = _record(BASE_M, "aaa", spec=other)
    good = {
        **_result(BASE_M, "aaa"),
        "metrics_is": BASE_M,
        "metrics_oos": {"trades": 2, "win_rate": 50.0, "net_pnl_usdt": 1.0},
        "diagnostics": {"holdout_months": ["2026-06"]},
    }
    verdict = evaluate(good, base, SPEC)
    assert verdict["status"] == "rebaseline" and verdict["delta"] is None
    base = _record(BASE_M, "aaa", engine=0)
    assert evaluate(good, base, SPEC)["status"] == "rebaseline"
    assert evaluate(_result({**BASE_M, "trades": 2}, "bbb"), base, SPEC)["status"] == "rejected"


def test_gate_rechecks_archives_and_summary() -> None:
    base = {**_record(BASE_M, "aaa"), "dataset_id": "original"}
    records = {"base.json": base}
    dataset = SimpleNamespace(dataset_id="modified")
    args = SimpleNamespace(base_ref="main", summary=None)
    result = _result(BASE_M, "aaa")
    with (
        patch("backtest.gate.load_spec", return_value=SPEC),
        patch("backtest.gate.load_ref_records", return_value=records.copy()),
        patch("backtest.gate.load_local_records", return_value=records),
        patch("backtest.gate.run_backtest", return_value=(result, dataset)),
        patch("backtest.gate._write_summary"),
    ):
        assert cmd_check(args) == 1
        dataset.dataset_id = "original"
        assert cmd_check(args) == 0
        result.update(engine_version=2, trades_hash="bbb")
        records["new.json"] = {
            **base, "id": "new", "baseline": {"id": "base"}, "result": result.copy()
        }
        assert cmd_check(args) == 0
        records["new.json"]["result"]["metrics"] = {**BASE_M, "win_rate": 100}
        assert cmd_check(args) == 1


if __name__ == "__main__":
    test_minute_archive()
    test_forming_hour_candle()
    test_minute_trigger_matches_ticker_samples()
    test_live_entry_and_historical_clock()
    test_window_boundary_keeps_state()
    test_short_confluence_threshold()
    test_replay_alerts_uses_scoring_engine()
    test_synthetic_pump_and_oos_split()
    test_stop_fill_price()
    test_funding_settles_open_position()
    test_replay_runs_end_to_end()
    test_gate_verdicts()
    test_gate_oos_floor()
    test_gate_rebaseline()
    test_gate_rechecks_archives_and_summary()
    print("ok")
