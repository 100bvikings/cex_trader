#!/usr/bin/env python3
"""Diagnose why overview/alerts last pump alert may be days old."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")


def find_db() -> Path:
    for p in (
        Path(os.environ.get("TRADES_DB", "")),
        Path("data/trades.db"),
        Path("/app/data/trades.db"),
        Path("/data/trades.db"),
    ):
        if p and p.is_file():
            return p
    raise SystemExit("trades.db not found")


def shanghai_date(iso: str | None) -> str:
    if not iso:
        return ""
    raw = str(iso).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")


def main() -> None:
    db_path = find_db()
    now_utc = datetime.now(timezone.utc)
    now_sh = now_utc.astimezone(SHANGHAI)
    print(f"=== db={db_path} size={db_path.stat().st_size} ===")
    print(f"=== utc_now={now_utc.isoformat()} shanghai={now_sh.isoformat()} ===")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    n = conn.execute("SELECT COUNT(*) AS n FROM alert_log").fetchone()["n"]
    mn = conn.execute("SELECT MIN(id) AS v FROM alert_log").fetchone()["v"]
    mx = conn.execute("SELECT MAX(id) AS v FROM alert_log").fetchone()["v"]
    print(f"alert_log count={n} min_id={mn} max_id={mx}")

    last = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, market, exchange,
                  signal_source, signal_time
           FROM alert_log ORDER BY id DESC LIMIT 8"""
    ).fetchall()
    print("=== recent 8 alerts by id ===")
    for r in last:
        print(
            {
                "id": r["id"],
                "symbol": r["symbol"],
                "type": r["alert_type"],
                "level": r["alert_level"],
                "score": r["score"],
                "signal_time": r["signal_time"],
                "sh": shanghai_date(r["signal_time"]),
            }
        )

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    print("tables", sorted(tables))
    if "runtime_state" in tables:
        rows = conn.execute(
            "SELECT key, updated_at, substr(value_json,1,240) AS v FROM runtime_state ORDER BY updated_at DESC"
        ).fetchall()
        print(f"=== runtime_state n={len(rows)} ===")
        for r in rows:
            print({"key": r["key"], "updated_at": r["updated_at"], "v": r["v"]})

    for fname in (
        "data/alert_cooldown.json",
        "/app/data/alert_cooldown.json",
        "data/config_overrides.yaml",
        "/app/data/config_overrides.yaml",
        "logs/debug/c_signals.log",
        "/app/logs/debug/c_signals.log",
    ):
        p = Path(fname)
        print(f"file {p} exists={p.is_file()} size={p.stat().st_size if p.is_file() else 0}")

    cpath = Path("/app/logs/debug/c_signals.log")
    if not cpath.is_file():
        cpath = Path("logs/debug/c_signals.log")
    if cpath.is_file():
        lines = cpath.read_text(errors="replace").splitlines()
        print(f"c_signals lines={len(lines)}")
        for line in lines[-8:]:
            print("C", line)

    cool = Path("/app/data/alert_cooldown.json")
    if not cool.is_file():
        cool = Path("data/alert_cooldown.json")
    if cool.is_file():
        data = json.loads(cool.read_text())
        print(f"=== cooldown n={len(data)} mtime={cool.stat().st_mtime} ===")
        items = list(data.items())
        naive = aware = 0
        latest = ""
        for k, v in items:
            s = str(v)
            if s > latest:
                latest = s
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    naive += 1
                else:
                    aware += 1
            except Exception:
                naive += 1
        print({"naive": naive, "aware": aware, "latest": latest})
        for k, v in items[-8:]:
            print("CD", k, v)
        for key in ("usdt_m:FRAXUSDT:PUMP_USDT_M", "usdt_m:ARKUSDT:PUMP_USDT_M", "usdt_m:BLUAIUSDT:PUMP_USDT_M"):
            print("CDKEY", key, data.get(key))

    mlog = Path("/app/logs/monitor.log")
    if not mlog.is_file():
        mlog = Path("logs/monitor.log")
    if mlog.is_file():
        print(f"=== monitor.log size={mlog.stat().st_size} mtime={datetime.fromtimestamp(mlog.stat().st_mtime, tz=timezone.utc).isoformat()} ===")
        # scan last ~8MB for alert-path clues since Dec 12
        with mlog.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 8_000_000))
            text = f.read().decode("utf-8", "replace")
        keys = (
            "Alert venue",
            "Analyze ",
            "failed",
            "Traceback",
            "ERROR",
            "Gainer scan",
            "notify",
            "create_task",
            "chip_leverage",
            "insert",
            "UNIQUE",
        )
        hits = [ln for ln in text.splitlines() if any(k in ln for k in keys)]
        print(f"monitor.log recent hits={len(hits)}")
        for ln in hits[-40:]:
            print("LOG", ln[:300])

    # public Binance futures 24h gainers right now + live score probe
    try:
        import urllib.request

        url = "https://fapi.binance.com/fapi/v1/ticker/24hr"
        with urllib.request.urlopen(url, timeout=15) as resp:
            tickers = json.loads(resp.read().decode())
        rows = []
        for t in tickers:
            sym = str(t.get("symbol") or "")
            if not sym.endswith("USDT") or "_" in sym:
                continue
            try:
                chg = float(t.get("priceChangePercent") or 0)
                vol = float(t.get("quoteVolume") or 0)
            except (TypeError, ValueError):
                continue
            if vol >= 1_000_000 and chg >= 5.0:
                rows.append((chg, vol, sym))
        rows.sort(reverse=True)
        print(f"=== binance futures gainers chg>=5 vol>=1M n={len(rows)} ===")
        for chg, vol, sym in rows[:15]:
            print(f"  {sym} +{chg:.2f}% vol={vol/1e6:.1f}M")

        import yaml
        from core.aggressive import apply_aggressive_mode
        from core.alert_intervals import buy_alert_kline_interval
        from core.models import Candle, Market
        from core.pump_detector import apply_gainer_scan_trigger, compute_pump_metrics
        from core.scoring.engine import ScoringEngine

        cfg = yaml.safe_load(Path("/app/config.yaml").read_text() if Path("/app/config.yaml").is_file() else Path("config.yaml").read_text())
        aggressive = str(os.environ.get("MONITOR_ARGS", "")).find("--aggressive") >= 0 or bool(
            (cfg.get("aggressive_mode") or {}).get("enabled")
        )
        if aggressive:
            cfg = apply_aggressive_mode({**cfg, "aggressive_mode": {**(cfg.get("aggressive_mode") or {}), "enabled": True}})
        interval = buy_alert_kline_interval(cfg)
        print(
            "=== scoring probe ===",
            {
                "MONITOR_ARGS": os.environ.get("MONITOR_ARGS"),
                "aggressive": aggressive,
                "buy_alert_kline_interval": interval,
                "alert_min_score": (cfg.get("scoring") or {}).get("alert_min_score"),
                "debug_log_c_level": (cfg.get("alerts") or {}).get("debug_log_c_level"),
            },
        )
        engine = ScoringEngine(cfg)
        engine.set_pump_config(cfg.get("pump", {}))
        for chg, vol, sym in rows[:5]:
            kurl = f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={interval}&limit=72"
            with urllib.request.urlopen(kurl, timeout=15) as resp:
                raw = json.loads(resp.read().decode())
            candles = [Candle.from_kline(k) for k in raw]
            metrics = compute_pump_metrics(candles, Market.USDT_M, cfg.get("pump", {}), {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}.get(interval, 5))
            metrics.quote_volume_24h = vol
            metrics.change_24h_pct = chg
            triggered = apply_gainer_scan_trigger(metrics, change_24h_pct=chg, min_change_24h_pct=5.0)
            score = engine.score_buy(candles, metrics, Market.USDT_M, alert_type="PUMP_USDT_M")
            level = engine.level_from_score(score)
            print(
                {
                    "symbol": sym,
                    "chg": round(chg, 2),
                    "interval": interval,
                    "candles": len(candles),
                    "triggered": triggered,
                    "windows": list(metrics.triggered_windows),
                    "score": score.total,
                    "level": level,
                    "momentum": getattr(score, "momentum", None),
                }
            )
            # dry-run post-score emit path that analyze_symbol uses
            from core.models import AlertLevel, AlertSignal, PumpMetrics
            from datetime import datetime, timezone
            from core.alert_manager import AlertManager
            from api.serializers import alert_signal_to_dict

            try:
                sig = AlertSignal(
                    symbol=sym,
                    market=Market.USDT_M,
                    alert_type="PUMP_USDT_M",
                    level=AlertLevel(level),
                    score=score,
                    price=float(candles[-1].close),
                    metrics=metrics,
                    signal_time=datetime.now(timezone.utc),
                    signal_source="binance_market",
                )
                payload = alert_signal_to_dict(sig)
                print("  serialize_ok", payload.get("alert_no"), payload.get("alert_level"))
                am = AlertManager(cfg, db=None, persist_cooldown=False)
                # do not mutate live cooldown; just exercise compare logic if key exists
                print("  should_emit_dry", am.should_emit(sig), "debug_c", am.debug_log_c)
            except Exception as exc:
                import traceback
                print("  emit_path_failed", type(exc).__name__, exc)
                traceback.print_exc()
    except Exception as exc:
        import traceback
        print("gainer probe failed:", exc)
        traceback.print_exc()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        raise
