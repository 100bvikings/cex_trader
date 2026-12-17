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


def print_resonance_after() -> None:
    db_path = find_db()
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT updated_at, value_json FROM runtime_state WHERE key='resonance_pending'"
    ).fetchone()
    print("resonance_updated", row[0] if row else None)
    pending = {}
    if row and row[1]:
        data = json.loads(row[1])
        pending = data.get("pending") or {}
    newest = []
    for _base, sides in pending.items():
        if not isinstance(sides, dict):
            continue
        for side, payload in sides.items():
            if isinstance(payload, dict):
                newest.append(
                    (
                        str(payload.get("signal_time") or ""),
                        payload.get("symbol"),
                        side,
                        payload.get("score"),
                    )
                )
    newest.sort(reverse=True)
    print("resonance_newest_after", newest[:5])
    for path in (
        Path("/app/logs/debug/c_signals.log"),
        Path("/app/data/alert_cooldown.json"),
    ):
        if path.is_file():
            st = path.stat()
            print(
                "after_file",
                str(path),
                "mtime",
                datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                "size",
                st.st_size,
            )


def main() -> None:
    if "--after" in sys.argv:
        print_resonance_after()
        return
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
    today_start_utc = now_sh.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    today_n = conn.execute(
        "SELECT COUNT(*) AS n FROM alert_log WHERE signal_time >= ?",
        (today_start_utc.isoformat(),),
    ).fetchone()["n"]
    print(
        "alerts_shanghai_today",
        {"date": now_sh.strftime("%Y-%m-%d"), "start_utc": today_start_utc.isoformat(), "n": today_n},
    )
    power_alerts = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, signal_time, signal_source
           FROM alert_log
           WHERE symbol LIKE 'POWER%'
           ORDER BY id DESC LIMIT 12"""
    ).fetchall()
    print("=== POWER alerts ===")
    for r in power_alerts:
        print(dict(r), "sh", shanghai_date(r["signal_time"]))
    power_today = [r for r in power_alerts if str(r["signal_time"] or "") >= today_start_utc.isoformat()]
    print("power_alerts_shanghai_today", len(power_today))
    bot_day_start = datetime(2026, 12, 17, 0, 0, 0, tzinfo=SHANGHAI).astimezone(timezone.utc)
    bot_day_end = datetime(2026, 12, 18, 0, 0, 0, tzinfo=SHANGHAI).astimezone(timezone.utc)
    bot_alerts = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, price, signal_time, score_breakdown
           FROM alert_log
           WHERE symbol LIKE 'BOT%'
             AND signal_time >= ? AND signal_time < ?
           ORDER BY id""",
        (bot_day_start.isoformat(), bot_day_end.isoformat()),
    ).fetchall()
    print("=== BOT alerts Shanghai 2026-12-17 ===", len(bot_alerts))
    for r in bot_alerts:
        detail = {}
        raw = r["score_breakdown"]
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {}
            if isinstance(parsed, dict):
                details = parsed.get("details") if isinstance(parsed.get("details"), dict) else parsed
                detail = {
                    "rsi": details.get("rsi"),
                    "change_1h_pct": details.get("change_1h_pct"),
                    "pump_score": details.get("pump_score"),
                    "entry_quality_delta": details.get("entry_quality_delta"),
                    "momentum": parsed.get("momentum"),
                }
        print(
            {
                "id": r["id"],
                "level": r["alert_level"],
                "score": r["score"],
                "price": r["price"],
                "signal_time": r["signal_time"],
                "sh": shanghai_date(r["signal_time"]),
                **detail,
            }
        )
    if "trade_records" in {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        bot_trades = conn.execute(
            """SELECT id, side, price, alert_type, alert_level, score, signal_time, pnl_usdt
               FROM trade_records
               WHERE symbol LIKE 'BOT%'
                 AND signal_time >= ? AND signal_time < ?
               ORDER BY id""",
            (bot_day_start.isoformat(), bot_day_end.isoformat()),
        ).fetchall()
        print("bot_trades_dec17", len(bot_trades))
        for r in bot_trades:
            print("BOT_TRADE", dict(r), "sh", shanghai_date(r["signal_time"]))
    if "strategy_events" in {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        bot_ev = conn.execute(
            """SELECT event_time, event_type, side, score, price, reason, details_json
               FROM strategy_events
               WHERE symbol LIKE 'BOT%'
                 AND event_time >= ? AND event_time < ?
               ORDER BY id""",
            (bot_day_start.isoformat(), bot_day_end.isoformat()),
        ).fetchall()
        print("bot_events_dec17", len(bot_ev))
        for r in bot_ev:
            print("BOT_EV", dict(r), "sh", shanghai_date(r["event_time"]))
    if "positions" in {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        bot_pos = conn.execute(
            """SELECT id, status, position_side, entry_price, entry_time, exit_time, leverage, margin_usdt
               FROM positions
               WHERE symbol LIKE 'BOT%' AND entry_time >= ?
               ORDER BY id DESC LIMIT 8""",
            (bot_day_start.isoformat(),),
        ).fetchall()
        print("bot_positions_since_dec17", [dict(r) for r in bot_pos])
    type_rows = conn.execute(
        """SELECT COALESCE(alert_type,'(none)') AS alert_type, COUNT(*) AS n
           FROM alert_log
           WHERE signal_time >= ?
           GROUP BY 1 ORDER BY n DESC""",
        (today_start_utc.isoformat(),),
    ).fetchall()
    print("alert_types_shanghai_today", [dict(r) for r in type_rows])
    recent_types = conn.execute(
        """SELECT COALESCE(alert_type,'(none)') AS alert_type, COUNT(*) AS n,
                  MAX(signal_time) AS last_time
           FROM alert_log
           WHERE signal_time >= '2026-12-01T00:00:00'
           GROUP BY 1 ORDER BY n DESC"""
    ).fetchall()
    print("alert_types_since_dec1", [dict(r) for r in recent_types])
    short_alerts = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, signal_time
           FROM alert_log
           WHERE alert_type LIKE 'SHORT%' OR alert_type LIKE '%SHORT%'
           ORDER BY id DESC LIMIT 8"""
    ).fetchall()
    print("recent_short_alerts", [dict(r) for r in short_alerts])
    import yaml

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "trade_records" in tables:
        trade_sides = conn.execute(
            """SELECT side, COALESCE(alert_type,'(none)') AS alert_type, COUNT(*) AS n
               FROM trade_records
               WHERE signal_time >= ?
               GROUP BY 1, 2 ORDER BY n DESC""",
            (today_start_utc.isoformat(),),
        ).fetchall()
        print("trade_sides_shanghai_today", [dict(r) for r in trade_sides])
        short_trades = conn.execute(
            """SELECT id, symbol, side, alert_type, signal_time, pnl_usdt
               FROM trade_records
               WHERE side LIKE '%short%' OR alert_type LIKE '%SHORT%'
               ORDER BY id DESC LIMIT 8"""
        ).fetchall()
        print("recent_short_trades", [dict(r) for r in short_trades])
    for cfg_path in (Path("/app/config.yaml"), Path("config.yaml"), Path("/app/data/config_overrides.yaml"), Path("data/config_overrides.yaml")):
        if cfg_path.is_file():
            try:
                loaded = yaml.safe_load(cfg_path.read_text()) or {}
            except Exception as exc:
                print("cfg_read_failed", str(cfg_path), type(exc).__name__, exc)
                continue
            short = (
                ((loaded.get("trading") or {}).get("futures_paper") or {})
                .get("open_triggers", {})
                .get("short", {})
            )
            print("short_modes", str(cfg_path), short.get("modes"), short.get("enabled"))
    power_detail = conn.execute(
        """SELECT id, alert_level, score, price, signal_time, score_breakdown
           FROM alert_log
           WHERE symbol='POWERUSDT' AND signal_time >= ?
           ORDER BY id""",
        (today_start_utc.isoformat(),),
    ).fetchall()
    print("=== POWER alert detail today ===")
    for r in power_detail:
        detail = {}
        raw = r["score_breakdown"]
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {}
            if isinstance(parsed, dict):
                details = parsed.get("details") if isinstance(parsed.get("details"), dict) else parsed
                detail = {
                    "rsi": details.get("rsi"),
                    "change_1h_pct": details.get("change_1h_pct"),
                    "pump_score": details.get("pump_score"),
                    "entry_quality_delta": details.get("entry_quality_delta"),
                    "momentum": parsed.get("momentum"),
                }
        print(
            {
                "id": r["id"],
                "level": r["alert_level"],
                "score": r["score"],
                "price": r["price"],
                "signal_time": r["signal_time"],
                "sh": shanghai_date(r["signal_time"]),
                **detail,
            }
        )
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "trade_records" in tables:
        power_trades = conn.execute(
            """SELECT id, side, price, quantity, cost_usdt, alert_type, alert_level, score,
                      signal_time, pnl_usdt, pnl_pct, created_at, fee_usdt
               FROM trade_records
               WHERE symbol='POWERUSDT' AND signal_time >= ?
               ORDER BY id""",
            (today_start_utc.isoformat(),),
        ).fetchall()
        print("power_trades_today", len(power_trades))
        for r in power_trades:
            print("POWER_TRADE", dict(r), "sh", shanghai_date(r["signal_time"]))
    if "positions" in tables:
        power_pos = conn.execute(
            """SELECT id, status, position_side, entry_price, entry_time, exit_time,
                      leverage, margin_usdt, peak_price, trough_price
               FROM positions
               WHERE symbol='POWERUSDT' AND entry_time >= ?
               ORDER BY id""",
            (today_start_utc.isoformat(),),
        ).fetchall()
        print("power_positions_today", len(power_pos))
        for r in power_pos:
            print("POWER_POS", dict(r))
    if "strategy_events" in tables:
        power_ev = conn.execute(
            """SELECT event_time, event_type, side, score, price, pnl_pct, reason
               FROM strategy_events
               WHERE symbol='POWERUSDT' AND event_time >= ?
               ORDER BY id""",
            (today_start_utc.isoformat(),),
        ).fetchall()
        print("power_events_today", len(power_ev))
        for r in power_ev:
            print("POWER_EV", dict(r), "sh", shanghai_date(r["event_time"]))

    last = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, market, exchange,
                  signal_source, signal_time
           FROM alert_log ORDER BY id DESC LIMIT 8"""
    ).fetchall()
    bio = conn.execute(
        """SELECT id, symbol, alert_level, score, signal_time
           FROM alert_log WHERE symbol IN ('BIOUSDT','VTHOUSDT')
           ORDER BY id DESC LIMIT 6"""
    ).fetchall()
    print("=== BIO/VTHO alerts ===")
    for r in bio:
        print(dict(r), "sh", shanghai_date(r["signal_time"]))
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
                "source": r["signal_source"],
                "sh": shanghai_date(r["signal_time"]),
            }
        )
    after = conn.execute(
        """SELECT id, symbol, alert_type, alert_level, score, signal_time, alert_no
           FROM alert_log
           WHERE signal_time >= '2026-12-11T22:00:00'
           ORDER BY id"""
    ).fetchall()
    print(f"=== alerts since 2026-12-11T22:00Z n={len(after)} ===")
    for r in after:
        print(dict(r), "sh", shanghai_date(r["signal_time"]))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(alert_log)")]
    print("alert_log_cols", cols)
    if "trade_records" in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        trades = conn.execute(
            """SELECT id, symbol, side, alert_type, signal_time, created_at
               FROM trade_records
               WHERE signal_time >= '2026-12-11T22:50:00'
               ORDER BY id DESC LIMIT 12"""
        ).fetchall()
        print(f"=== trades after last alert n_shown={len(trades)} ===")
        for r in trades:
            print(dict(r), "sh", shanghai_date(r["signal_time"]))
        trade_n = conn.execute(
            "SELECT COUNT(*) AS n FROM trade_records WHERE signal_time >= '2026-12-12T00:42:21'"
        ).fetchone()["n"]
        print("trades_since_c_cutoff", trade_n)
        kinds = conn.execute(
            """SELECT COALESCE(alert_type,'(none)') AS alert_type, COUNT(*) AS n
               FROM trade_records
               WHERE signal_time >= '2026-12-12T00:42:21'
               GROUP BY 1 ORDER BY n DESC"""
        ).fetchall()
        print("trade_types_since_c_cutoff", [dict(r) for r in kinds])
    if "strategy_events" in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        ev = conn.execute(
            """SELECT event_type, COALESCE(alert_type,'(none)') AS alert_type, COUNT(*) AS n,
                      MAX(event_time) AS last_time
               FROM strategy_events
               WHERE event_time >= '2026-12-11T22:50:00'
               GROUP BY 1, 2
               ORDER BY n DESC
               LIMIT 30"""
        ).fetchall()
        print("strategy_events_since_last_alert", [dict(r) for r in ev])
        pump_ev = conn.execute(
            """SELECT id, event_type, symbol, alert_type, score, event_time, reason
               FROM strategy_events
               WHERE event_time >= '2026-12-11T22:50:00'
                 AND COALESCE(alert_type,'') IN ('PUMP_USDT_M','PUMP_SPOT','RESONANCE')
               ORDER BY id DESC LIMIT 12"""
        ).fetchall()
        print("pump_strategy_events", [dict(r) for r in pump_ev])

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    print("tables", sorted(tables))
    if "runtime_state" in tables:
        rows = conn.execute(
            "SELECT key, updated_at, substr(value_json,1,240) AS v FROM runtime_state ORDER BY updated_at DESC"
        ).fetchall()
        print(f"=== runtime_state n={len(rows)} ===")
        for r in rows:
            print({"key": r["key"], "updated_at": r["updated_at"], "v": r["v"]})
        pending_row = conn.execute(
            "SELECT value_json FROM runtime_state WHERE key='resonance_pending'"
        ).fetchone()
        if pending_row:
            pending = json.loads(pending_row["value_json"] or "{}")
            sides = pending.get("pending") or pending
            print("resonance_pending_bases", sorted(sides)[:40], "n", len(sides))
            newest = []
            for base, mkts in (sides.items() if isinstance(sides, dict) else []):
                if not isinstance(mkts, dict):
                    continue
                for side, payload in mkts.items():
                    if isinstance(payload, dict):
                        newest.append((str(payload.get("signal_time") or ""), base, side, payload.get("symbol")))
            newest.sort(reverse=True)
            markets = {}
            both = []
            for base, mkts in (sides.items() if isinstance(sides, dict) else []):
                if not isinstance(mkts, dict):
                    continue
                keys = tuple(sorted(mkts))
                markets[keys] = markets.get(keys, 0) + 1
                if "spot" in mkts and "usdt_m" in mkts:
                    both.append(base)
            print("resonance_market_sets", markets, "both_sides", both[:20], "both_n", len(both))
            spot_newest = [row for row in newest if row[2] == "spot"][:6]
            fut_newest = [row for row in newest if row[2] == "usdt_m"][:3]
            print("resonance_newest_spot", spot_newest)
            print("resonance_newest_usdt_m", fut_newest)
            print("resonance_power", (sides.get("POWER") if isinstance(sides, dict) else None))
            for base in both:
                print("resonance_both", base, sides.get(base))
            print("resonance_newest", newest[:8])
            for ts, base, side, sym in newest[:6]:
                payload = ((sides.get(base) or {}).get(side) or {})
                print("resonance_row", payload)
            naive_n = aware_n = bad_n = 0
            naive_samples = []
            for base, mkts in (sides.items() if isinstance(sides, dict) else []):
                if not isinstance(mkts, dict):
                    continue
                for side, payload in mkts.items():
                    if not isinstance(payload, dict):
                        continue
                    raw = str(payload.get("signal_time") or "")
                    try:
                        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    except ValueError:
                        bad_n += 1
                        continue
                    if dt.tzinfo is None:
                        naive_n += 1
                        if len(naive_samples) < 5:
                            naive_samples.append((base, side, raw))
                    else:
                        aware_n += 1
            print(
                "resonance_timezones",
                {"aware": aware_n, "naive": naive_n, "bad": bad_n, "naive_samples": naive_samples},
            )
        seq = conn.execute(
            "SELECT name, seq FROM sqlite_sequence WHERE name='alert_log'"
        ).fetchone()
        print("alert_log_seq", dict(seq) if seq else None)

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
        power_c = [line for line in lines if "POWER" in line and line.startswith("2026-12-16")]
        print("power_c_today", len(power_c))
        for line in power_c[-12:]:
            print("POWER_C", line)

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
        for key in (
            "usdt_m:FRAXUSDT:PUMP_USDT_M",
            "usdt_m:ARKUSDT:PUMP_USDT_M",
            "usdt_m:BLUAIUSDT:PUMP_USDT_M",
            "usdt_m:VTHOUSDT:PUMP_USDT_M",
            "usdt_m:SUPERUSDT:PUMP_USDT_M",
            "usdt_m:BIOUSDT:PUMP_USDT_M",
            "usdt_m:POWERUSDT:PUMP_USDT_M",
        ):
            print("CDKEY", key, data.get(key))
        # Replay live AlertManager emit against copied state; never write production files.
        try:
            from core.models import AlertLevel, AlertSignal, Market, PumpMetrics, ScoreBreakdown
            from core.alert_manager import AlertManager
            from core.config_manager import ConfigManager

            live_cfg = ConfigManager(
                Path("/app/config.yaml"),
                aggressive_cli="--aggressive" in str(os.environ.get("MONITOR_ARGS", "")),
            ).get_effective()
            am = AlertManager(live_cfg, db=None, persist_cooldown=False)
            am._cooldown = {
                k: datetime.fromisoformat(str(v).replace("Z", "+00:00")) for k, v in data.items()
            }
            am._debug_path = Path("/tmp/diag_c_signals.log")
            am._cooldown_path = Path("/tmp/diag_alert_cooldown.json")
            now = datetime.now(timezone.utc)
            for sym, score_v, level_v in (
                ("SUPERUSDT", 69.6, "B"),
                ("VTHOUSDT", 64.1, "B"),
                ("FHEUSDT", 34.4, "C"),
            ):
                sig = AlertSignal(
                    symbol=sym,
                    market=Market.USDT_M,
                    alert_type="PUMP_USDT_M",
                    level=AlertLevel(level_v),
                    score=ScoreBreakdown(total=score_v),
                    price=1.0,
                    metrics=PumpMetrics(),
                    signal_time=now,
                    signal_source="binance_market",
                )
                print("live_am_emit", sym, level_v, am.should_emit(sig), "debug_c", am.debug_log_c)
        except Exception as exc:
            import traceback
            print("live_am_emit_failed", type(exc).__name__, exc)
            traceback.print_exc()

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
        power_row = next((row for row in rows if row[2] == "POWERUSDT"), None)
        print("power_gainer_row", None if power_row is None else {
            "chg": round(power_row[0], 2),
            "vol": power_row[1],
            "rank": rows.index(power_row) + 1,
        })
        try:
            with urllib.request.urlopen(
                "https://fapi.binance.com/fapi/v1/ticker/24hr?symbol=POWERUSDT", timeout=15
            ) as resp:
                tick = json.loads(resp.read().decode())
            print(
                "power_ticker",
                {
                    "last": tick.get("lastPrice"),
                    "chg": tick.get("priceChangePercent"),
                    "vol": tick.get("quoteVolume"),
                    "high": tick.get("highPrice"),
                    "low": tick.get("lowPrice"),
                },
            )
        except Exception as exc:
            print("power_ticker_failed", type(exc).__name__, exc)
        try:
            start_ms = int(datetime(2026, 12, 16, 7, 50, tzinfo=timezone.utc).timestamp() * 1000)
            kurl = (
                "https://fapi.binance.com/fapi/v1/klines?symbol=POWERUSDT"
                f"&interval=1m&startTime={start_ms}&limit=1500"
            )
            with urllib.request.urlopen(kurl, timeout=20) as resp:
                kl = json.loads(resp.read().decode())
            print("power_1m_n", len(kl))
            entry_ms = int(datetime(2026, 12, 16, 7, 52, tzinfo=timezone.utc).timestamp() * 1000)
            after = [k for k in kl if int(k[0]) >= entry_ms]
            if after:
                entry = float(after[0][1])
                highs = [float(k[2]) for k in after]
                lows = [float(k[3]) for k in after]
                last = float(after[-1][4])
                max_high = max(highs)
                min_low = min(lows)
                print(
                    "power_path_from_a",
                    {
                        "entry_open": entry,
                        "first_bar": datetime.fromtimestamp(after[0][0] / 1000, timezone.utc).isoformat(),
                        "last_bar": datetime.fromtimestamp(after[-1][0] / 1000, timezone.utc).isoformat(),
                        "last_close": last,
                        "max_high": max_high,
                        "min_low": min_low,
                        "max_up_pct": round((max_high / entry - 1) * 100, 3),
                        "max_down_pct": round((min_low / entry - 1) * 100, 3),
                        "hold_to_now_pct": round((last / entry - 1) * 100, 3),
                    },
                )
                marks = []
                for k in after:
                    ts = datetime.fromtimestamp(int(k[0]) / 1000, timezone.utc)
                    hi = float(k[2])
                    lo = float(k[3])
                    for name, level, side in (
                        ("up_0.5", entry * 1.005, "high"),
                        ("up_1.5", entry * 1.015, "high"),
                        ("up_4", entry * 1.04, "high"),
                        ("down_1", entry * 0.99, "low"),
                    ):
                        hit = hi >= level if side == "high" else lo <= level
                        if hit and name not in {m["name"] for m in marks}:
                            marks.append({"name": name, "utc": ts.isoformat(), "high": hi, "low": lo})
                print("power_first_hits", marks)
                # conservative 1m replay: stop 1% price, stale if 28m peak < 0.5%,
                # first TP 1.5% close half, second 4% close 35% of original
                stop = entry * 0.99
                peak = entry
                qty = 1.0
                realized = 0.0
                events = []
                stale_checked = False
                for k in after:
                    ts = datetime.fromtimestamp(int(k[0]) / 1000, timezone.utc)
                    hi = float(k[2])
                    lo = float(k[3])
                    cl = float(k[4])
                    held_min = (int(k[0]) - entry_ms) / 60000
                    if lo <= stop:
                        realized += qty * ((stop / entry) - 1)
                        events.append({"utc": ts.isoformat(), "exit": "stop", "px": stop, "qty": qty})
                        qty = 0.0
                        break
                    peak = max(peak, hi)
                    if qty > 0.5 and hi >= entry * 1.015:
                        realized += 0.5 * 0.015
                        qty -= 0.5
                        events.append({"utc": ts.isoformat(), "exit": "tp1", "px": entry * 1.015})
                    if qty > 0.15 and hi >= entry * 1.04:
                        close_qty = 0.35
                        realized += close_qty * 0.04
                        qty -= close_qty
                        events.append({"utc": ts.isoformat(), "exit": "tp2", "px": entry * 1.04})
                    if not stale_checked and held_min >= 28:
                        stale_checked = True
                        if (peak / entry - 1) * 100 < 0.5 and qty > 0:
                            realized += qty * ((cl / entry) - 1)
                            events.append({"utc": ts.isoformat(), "exit": "stale", "px": cl, "qty": qty})
                            qty = 0.0
                            break
                if qty > 0:
                    realized += qty * ((last / entry) - 1)
                    events.append({"exit": "hold_now", "px": last, "qty": qty})
                fee = 0.0004 * 2
                print(
                    "power_rule_replay",
                    {
                        "events": events,
                        "gross_pct": round(realized * 100, 3),
                        "net_pct_after_taker": round((realized - fee) * 100, 3),
                        "roe_5x_net_pct": round((realized - fee) * 5 * 100, 2),
                    },
                )
        except Exception as exc:
            print("power_path_failed", type(exc).__name__, exc)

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
                "long_min_score": (
                    ((cfg.get("trading") or {}).get("futures_paper") or {})
                    .get("open_triggers", {})
                    .get("long", {})
                    .get("min_score")
                ),
            },
        )
        engine = ScoringEngine(cfg)
        engine.set_pump_config(cfg.get("pump", {}))
        score_rows = list(rows[:5])
        if power_row is not None and power_row not in score_rows:
            score_rows.append(power_row)
        for chg, vol, sym in score_rows:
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
            from core.models import AlertLevel, AlertSignal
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
                am.debug_log_c = False
                print("  should_emit_dry", am.should_emit(sig), "debug_c", am.debug_log_c)
            except Exception as exc:
                import traceback
                print("  emit_path_failed", type(exc).__name__, exc)
                traceback.print_exc()

        analyze_rows = list(rows[:8])
        if power_row is not None and power_row not in analyze_rows:
            analyze_rows.append(power_row)
        probe_live_analyze(cfg, analyze_rows)
        probe_swallowed_analyze(analyze_rows[:3] if power_row is None else [power_row])
    except Exception as exc:
        import traceback
        print("gainer probe failed:", exc)
        traceback.print_exc()


def probe_live_analyze(cfg: dict, rows: list[tuple[float, float, str]]) -> None:
    """Replay analyze_symbol steps with the live REST client; do not emit or persist."""
    import inspect
    import traceback

    from binance.futures_metrics import FuturesMetricsClient
    from binance.rest_client import BinanceRestClient
    from core.alert_intervals import buy_alert_kline_interval, interval_minutes_for
    from core.alert_manager import AlertManager
    from core.config_manager import ConfigManager
    from core.models import AlertLevel, AlertSignal, Candle, Market
    from core.profit_management import sector_of_symbol
    from core.pump_detector import apply_gainer_scan_trigger, compute_pump_metrics
    from core.resonance import PendingPump, ResonanceTracker
    from core.scoring.engine import ScoringEngine
    from api.serializers import alert_signal_to_dict
    from live.services import scan as scan_mod

    print("=== live analyze replica ===")
    src = inspect.getsource(scan_mod.ScanService.analyze_symbol)
    print(
        "scan_flags",
        {
            "state.sector_heat": "self._h.state.sector_heat" in src,
            "legacy._sector_heat": "self._h._sector_heat" in src,
            "score.chip_leverage": "score.chip_leverage" in src,
            "logger.debug Analyze": 'logger.debug("Analyze %s failed' in src
            or "logger.debug('Analyze %s failed" in src,
        },
    )
    try:
        mgr = ConfigManager(Path("/app/config.yaml"), aggressive_cli="--aggressive" in str(os.environ.get("MONITOR_ARGS", "")))
        live_cfg = mgr.get_effective()
        print(
            "effective_cfg",
            {
                "alert_min_score": (live_cfg.get("scoring") or {}).get("alert_min_score"),
                "debug_log_c_level": (live_cfg.get("alerts") or {}).get("debug_log_c_level"),
                "buy_alert_kline_interval": buy_alert_kline_interval(live_cfg),
                "futures_base_url": (live_cfg.get("binance") or {}).get("futures_base_url"),
                "overrides_exists": Path("/app/data/config_overrides.yaml").is_file(),
            },
        )
        cfg = live_cfg
    except Exception as exc:
        print("config_manager_failed", type(exc).__name__, exc)
        traceback.print_exc()

    bcfg = cfg.get("binance") or {}
    rest = BinanceRestClient(
        str(bcfg.get("spot_base_url") or "https://api.binance.com"),
        str(bcfg.get("futures_base_url") or "https://fapi.binance.com"),
        float(bcfg.get("request_delay", 0.05) or 0.05),
    )
    metrics_client = FuturesMetricsClient(str(bcfg.get("futures_base_url") or "https://fapi.binance.com"))
    engine = ScoringEngine(cfg)
    engine.set_pump_config(cfg.get("pump", {}))
    interval = buy_alert_kline_interval(cfg)
    iv_min = interval_minutes_for(interval)
    resonance = ResonanceTracker.from_config(cfg)
    am = AlertManager(cfg, db=None, persist_cooldown=False)
    am.debug_log_c = False
    heat: dict[str, float] = {}
    levels = {"A": 0, "B": 0, "C": 0, "fail": 0}

    for chg, vol, sym in rows:
        step = "start"
        try:
            step = "klines"
            raw = rest.get_klines(sym, interval, market="usdt_m", limit=72)
            candles = [Candle.from_kline(k) for k in raw]
            if not candles:
                print({"symbol": sym, "step": step, "empty_candles": True})
                levels["fail"] += 1
                continue
            step = "metrics"
            metrics = compute_pump_metrics(candles, Market.USDT_M, cfg.get("pump", {}), iv_min)
            metrics.quote_volume_24h = vol
            metrics.change_24h_pct = chg
            triggered = apply_gainer_scan_trigger(metrics, change_24h_pct=chg, min_change_24h_pct=5.0)
            step = "score"
            score = engine.score_buy(candles, metrics, Market.USDT_M, alert_type="PUMP_USDT_M")
            step = "sector"
            sec = sector_of_symbol(sym)
            prev = float(heat.get(sec, float(metrics.change_24h_pct or 0)))
            heat[sec] = prev * 0.7 + float(metrics.change_24h_pct or 0) * 0.3
            step = "leverage"
            lev_score, _ = metrics_client.score_leverage(
                sym,
                cfg.get("scoring", {}).get("dimensions", {}).get("chip_leverage", {}).get("usdt_m", {}),
            )
            score.chip_leverage = lev_score
            step = "level"
            level = AlertLevel(engine.level_from_score(score))
            signal_time = datetime.now(timezone.utc)
            step = "resonance"
            pending = PendingPump(sym, "usdt_m", score.total, float(candles[-1].close), signal_time, "PUMP_USDT_M")
            suppress, merged = resonance.register(pending)
            step = "signal"
            signal = AlertSignal(
                symbol=sym,
                market=Market.USDT_M,
                alert_type="PUMP_USDT_M",
                level=level,
                score=score,
                price=float(candles[-1].close),
                metrics=metrics,
                signal_time=signal_time,
                signal_source="binance_market",
            )
            step = "serialize"
            alert_signal_to_dict(signal)
            step = "should_emit"
            am._debug_path = Path("/tmp/diag_c_signals.log")
            emit = am.should_emit(signal)
            levels[level.value] = levels.get(level.value, 0) + 1
            details = score.details or {}
            print(
                {
                    "symbol": sym,
                    "chg": round(chg, 2),
                    "triggered": triggered,
                    "windows": list(metrics.triggered_windows),
                    "score": score.total,
                    "level": level.value,
                    "pump_score": details.get("pump_score"),
                    "entry_quality": details.get("entry_quality"),
                    "rsi": details.get("rsi"),
                    "lev": lev_score,
                    "suppress": suppress,
                    "merged": bool(merged),
                    "should_emit": emit,
                    "last_close": candles[-1].close,
                    "last_open_time": getattr(candles[-1], "open_time", None),
                }
            )
        except Exception as exc:
            levels["fail"] += 1
            print({"symbol": sym, "failed_step": step, "error": f"{type(exc).__name__}: {exc}"})
            traceback.print_exc()
    print("replica_levels", levels)
    rest.close()
    metrics_client.close()


def probe_swallowed_analyze(rows: list[tuple[float, float, str]]) -> None:
    """Run the production analyze_symbol path on a DB copy and print swallowed errors."""
    import asyncio
    import shutil
    import traceback

    import live.services.scan as scan_mod
    from core.config_manager import ConfigManager
    from core.models import Market
    from monitor import LiveMonitor

    print("=== swallowed analyze probe ===")
    src_db = Path("/app/data/trades.db")
    if not src_db.is_file():
        src_db = Path("data/trades.db")
    dst_db = Path("/tmp/alert-probe.db")
    shutil.copy2(src_db, dst_db)
    for suffix in ("-wal", "-shm"):
        side = Path(str(src_db) + suffix)
        if side.exists():
            shutil.copy2(side, Path(str(dst_db) + suffix))

    aggressive = "--aggressive" in str(os.environ.get("MONITOR_ARGS", ""))
    mgr = ConfigManager(Path("/app/config.yaml"), aggressive_cli=aggressive)
    cfg = mgr.get_effective()
    cfg.setdefault("runtime", {})["db_path"] = str(dst_db)
    mon = LiveMonitor(cfg, aggressive=aggressive, config_path="/app/config.yaml")

    cool_src = Path("/app/data/alert_cooldown.json")
    cool_dst = Path("/tmp/alert-probe-cooldown.json")
    if cool_src.is_file():
        shutil.copy2(cool_src, cool_dst)
    mon.alert_manager._cooldown_path = cool_dst
    mon.alert_manager._load_cooldown()
    mon.alert_manager._debug_path = Path("/tmp/alert-probe-c.log")
    mon.alert_manager.persist_cooldown = True

    emit_calls: list[tuple[str, str, float, bool]] = []
    orig_emit = mon.alert_manager.should_emit

    def wrapped_emit(signal):
        result = orig_emit(signal)
        level = getattr(signal.level, "value", signal.level)
        emit_calls.append((signal.symbol, str(level), float(signal.score.total), bool(result)))
        print("probe_should_emit", signal.symbol, level, signal.score.total, result)
        return result

    mon.alert_manager.should_emit = wrapped_emit

    async def _no_open(*_a, **kwargs):
        print("probe_open_stub", kwargs.get("symbol"), kwargs.get("alert_type"))

    mon.open_flow.emit_buy_from_alert = _no_open
    mon.open_flow.emit_futures_from_alert = _no_open
    mon.notify.push_dashboard_event = lambda *_a, **_k: None

    def debug_hook(msg, *args):
        text = msg % args if args else str(msg)
        print("probe_scan_debug", text)
        if "failed" in text:
            traceback.print_exc()

    scan_mod.logger.debug = debug_hook

    pending = getattr(mon.resonance, "_pending", {}) or {}
    naive = 0
    for sides in pending.values():
        if not isinstance(sides, dict):
            continue
        for pump in sides.values():
            ts = getattr(pump, "signal_time", None)
            if ts is not None and getattr(ts, "tzinfo", None) is None:
                naive += 1
    print("probe_loaded_resonance", {"bases": len(pending), "naive_times": naive})

    for chg, vol, sym in rows:
        emit_calls.clear()
        try:
            asyncio.run(
                mon.scan.analyze_symbol(
                    sym,
                    Market.USDT_M,
                    0.0,
                    quote_volume_24h=vol,
                    change_24h_pct=chg,
                    source="gainer",
                )
            )
            print("probe_analyze_returned", sym, "emit_calls", list(emit_calls))
        except Exception as exc:
            print("probe_analyze_raised", sym, type(exc).__name__, exc)
            traceback.print_exc()
    mon.rest.close()
    mon.futures_metrics.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        raise
