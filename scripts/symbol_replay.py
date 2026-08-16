#!/usr/bin/env python3
"""Replay pump detection + scoring for symbols over recent history."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from backtest.data_loader import load_candles, ms_to_datetime, parse_interval_minutes
from binance.rest_client import BinanceRestClient
from core.aggressive import apply_aggressive_mode
from core.alert_intervals import buy_alert_kline_interval, sell_alert_kline_interval
from core.config import load_config
from core.models import AlertLevel, Candle, Market
from core.pump_detector import compute_pump_metrics, has_pump_trigger
from core.scoring.engine import ScoringEngine
from core.sell_detector import SellDetector


def analyze_window(
    scoring: ScoringEngine,
    candles: list[Candle],
    *,
    interval: str,
    market: Market = Market.SPOT,
    pump_cfg: dict,
) -> dict | None:
    iv_min = parse_interval_minutes(interval)
    metrics = compute_pump_metrics(candles, market, pump_cfg, iv_min)
    if not has_pump_trigger(metrics):
        return None
    score = scoring.score_buy(candles, metrics, market, alert_type="PUMP_SPOT")
    level = scoring.level_from_score(score)
    return {
        "score": score.total,
        "level": level,
        "momentum": score.momentum,
        "rsi": score.details.get("rsi"),
        "triggered": metrics.triggered_windows,
        "chg_1m": round(metrics.change_1m_pct, 2),
        "chg_5m": round(metrics.change_5m_pct, 2),
        "chg_1h": round(metrics.change_1h_pct, 2),
        "chg_4h": round(metrics.change_4h_pct, 2),
        "chg_24h": round(metrics.change_24h_pct, 2),
        "vr5": round(metrics.volume_ratio_5m, 2),
        "price": metrics.last_price,
    }


def replay_symbol(
    rest: BinanceRestClient,
    scoring: ScoringEngine,
    sell_detector: SellDetector,
    symbol: str,
    *,
    config: dict,
    days: float = 2,
) -> None:
    pump_cfg = config.get("pump", {})
    buy_iv = buy_alert_kline_interval(config)
    sell_iv = sell_alert_kline_interval(config)
    buy_triggers = config.get("trading", {}).get("buy_triggers", {})
    allowed_levels = set(buy_triggers.get("alert_levels", ["S", "A"]))
    alert_min = config.get("scoring", {}).get("alert_min_score", 50)
    strong_min = config.get("scoring", {}).get("strong_alert_min_score", 62)

    end = datetime.now(timezone.utc)
    # 4h 评分至少需要 ~72 根 K 线（与 monitor 一致）
    iv_min = parse_interval_minutes(buy_iv)
    bars_needed = max(72, int(days * 24 * 60 / iv_min) + 10)
    hist_days = max(days, bars_needed * iv_min / (24 * 60) + 1)
    start = end - timedelta(days=hist_days)

    print(f"\n{'='*72}")
    print(f"{symbol}  回放 {start.date()} ~ {end.date()}  买入K线={buy_iv}  卖出巡检={sell_iv}")
    print(f"告警阈值: B>={alert_min}  A>={strong_min}  可买等级={sorted(allowed_levels)}")
    print(f"{'='*72}")

    buy_candles = load_candles(rest, symbol, buy_iv, start, end, market="spot")
    sell_candles = load_candles(rest, symbol, sell_iv, start, end, market="spot")
    ticker_5m = load_candles(rest, symbol, "5m", start, end, market="spot")

    buy_hits: list[tuple[datetime, dict]] = []
    min_hist = 49 if buy_iv != "4h" else 49  # 4h 下 change_4h 需 48 根
    for i in range(min_hist, len(buy_candles)):
        window = buy_candles[: i + 1]
        ts = ms_to_datetime(window[-1].close_time)
        hit = analyze_window(scoring, window, interval=buy_iv, pump_cfg=pump_cfg)
        if hit and hit["level"] in ("S", "A", "B"):
            buyable = hit["level"] in allowed_levels
            buy_hits.append((ts, {**hit, "buyable": buyable}))

    print(f"\n【买入告警模拟】共 {len(buy_hits)} 次 pump 触发且评分≥B")
    if not buy_hits:
        # diagnose latest bar
        if len(buy_candles) >= min_hist:
            window = buy_candles
            metrics = compute_pump_metrics(window, Market.SPOT, pump_cfg, parse_interval_minutes(buy_iv))
            score = scoring.score_buy(window, metrics, Market.SPOT)
            print("  当前最新一根K线诊断:")
            print(f"    pump触发: {metrics.triggered_windows or '无'}")
            print(f"    涨幅 1h/4h/24h: {metrics.change_1h_pct:.1f}% / {metrics.change_4h_pct:.1f}% / {metrics.change_24h_pct:.1f}%")
            print(f"    量比5m: {metrics.volume_ratio_5m:.2f}")
            print(f"    评分: {score.total} ({scoring.level_from_score(score)})  RSI={score.details.get('rsi')}")
        else:
            print("  K线数据不足")
    else:
        for ts, h in buy_hits[-12:]:
            flag = "✓可买" if h["buyable"] else "✗B级不买"
            print(
                f"  {ts.strftime('%m-%d %H:%M')} UTC  {h['level']:1} {h['score']:5.1f}  "
                f"${h['price']:.6g}  触发={','.join(h['triggered'])}  "
                f"4h={h['chg_4h']:+.1f}% 24h={h['chg_24h']:+.1f}%  RSI={h['rsi']}  [{flag}]"
            )

    # simulate sell if had bought at best A alert
    best_a = [(ts, h) for ts, h in buy_hits if h["level"] == "A" and h["buyable"]]
    if best_a and sell_candles:
        entry_ts, entry = best_a[0]
        entry_price = entry["price"]
        pos = {
            "entry_price": entry_price,
            "entry_cost_usdt": 100,
            "quantity": 100 / entry_price,
            "peak_price": entry_price,
            "entry_time": entry_ts.isoformat(),
        }
        sell_iv_min = parse_interval_minutes(sell_iv)
        sells: list[tuple[datetime, str, float]] = []
        window: list[Candle] = []
        for c in sell_candles:
            if ms_to_datetime(c.close_time) < entry_ts:
                continue
            window.append(c)
            if len(window) < 20:
                continue
            ct = ms_to_datetime(c.close_time)
            mark = max(c.high, c.close)
            if mark > pos["peak_price"]:
                pos["peak_price"] = mark
            hit = sell_detector.check(symbol, window[-72:], pos, ct, sell_iv_min)
            if hit:
                sells.append((ct, hit.alert_type, hit.price))
                break
        print(f"\n【卖出模拟】假设在最早A级告警买入 @ {entry_price:.6g} ({entry_ts.strftime('%m-%d %H:%M')})")
        if sells:
            ct, typ, px = sells[0]
            pnl = (px - entry_price) / entry_price * 100
            print(f"  触发 {typ} @ {px:.6g} ({ct.strftime('%m-%d %H:%M')})  盈亏 {pnl:+.1f}%")
        else:
            last = sell_candles[-1].close
            pnl = (last - entry_price) / entry_price * 100
            print(f"  未触发止损/止盈，现价 {last:.6g}  浮动 {pnl:+.1f}%")

    # 5m wake-up check: how often would ticker scan fire?
    th_1m = pump_cfg.get("spot", {}).get("rolling_1m", {}).get("min_price_change_pct", 1.5)
    th_5m = pump_cfg.get("spot", {}).get("rolling_5m", {}).get("min_price_change_pct", 3.0)
    wake_count = 0
    for i in range(12, len(ticker_5m)):
        w = ticker_5m[: i + 1]
        m = compute_pump_metrics(w, Market.SPOT, pump_cfg, 5)
        if m.change_1m_pct >= th_1m or m.change_5m_pct >= th_5m:
            wake_count += 1
    print(f"\n【扫描唤醒】5m K线中满足 1m≥{th_1m}% 或 5m≥{th_5m}% 的窗口: {wake_count}/{max(len(ticker_5m)-12,0)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("symbols", nargs="+", default=["CREAMUSDT", "PNTUSDT", "COTIUSDT"])
    parser.add_argument("--days", type=float, default=2.5)
    parser.add_argument("--aggressive", action="store_true", default=True)
    args = parser.parse_args()

    config = load_config()
    if args.aggressive:
        config = apply_aggressive_mode({**config, "aggressive_mode": {**config.get("aggressive_mode", {}), "enabled": True}})

    rest = BinanceRestClient(
        config["binance"]["spot_base_url"],
        config["binance"]["futures_base_url"],
        config["binance"].get("request_delay", 0.05),
    )
    scoring = ScoringEngine(config)
    scoring.set_pump_config(config.get("pump", {}))
    sell_detector = SellDetector(config, scoring, aggressive=True)

    try:
        for sym in args.symbols:
            replay_symbol(rest, scoring, sell_detector, sym, config=config, days=args.days)
    finally:
        rest.close()


if __name__ == "__main__":
    main()
