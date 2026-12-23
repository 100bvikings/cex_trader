#!/usr/bin/env python3
"""VPS 诊断：最大持仓是否被突破 + 近几日合约盈亏结构。"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

try:
    import yaml
except ImportError:  # host fallback without container deps
    yaml = None  # type: ignore

ROOT = Path(__file__).resolve().parent
for candidate in (Path("/app"), Path.cwd(), ROOT.parent):
    if (candidate / "trading").is_dir() and str(candidate) not in __import__("sys").path:
        __import__("sys").path.insert(0, str(candidate))

SH = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc

DB_CANDIDATES = [
    Path("/app/data/trades.db"),
    Path("/app/data/trading.db"),
    Path("data/trades.db"),
    Path("data/trading.db"),
]
CFG_CANDIDATES = [
    Path("/app/config.yaml"),
    Path("config.yaml"),
]
OVERRIDE_CANDIDATES = [
    Path("/app/data/config_overrides.yaml"),
    Path("data/config_overrides.yaml"),
]


def _parse_ts(v: Any) -> datetime | None:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        if s.isdigit():
            n = int(s)
            if n > 10_000_000_000:
                n //= 1000
            return datetime.fromtimestamp(n, tz=UTC)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except Exception:
        return None


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if yaml is None:
        # Minimal fallback: only the keys this diagnose needs
        out: dict[str, Any] = {"trading": {"futures_paper": {}, "circuit_breaker": {}, "replace_when_full": {}}}
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("max_open_positions:"):
                out["trading"]["futures_paper"]["max_open_positions"] = int(s.split(":", 1)[1].strip())
            if s.startswith("daily_loss_limit_usdt:"):
                out["trading"]["circuit_breaker"]["daily_loss_limit_usdt"] = float(s.split(":", 1)[1].strip())
        return out
    data = yaml.safe_load(text) or {}
    return data if isinstance(data, dict) else {}


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in overlay.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _shanghai_day(dt: datetime) -> str:
    return dt.astimezone(SH).strftime("%Y-%m-%d")


def main() -> None:
    db_path = next((p for p in DB_CANDIDATES if p.exists()), None)
    if db_path is None:
        raise SystemExit(f"NO_DB {[str(p) for p in DB_CANDIDATES]}")
    cfg_path = next((p for p in CFG_CANDIDATES if p.exists()), None)
    ov_path = next((p for p in OVERRIDE_CANDIDATES if p.exists()), None)
    cfg = _load_yaml(cfg_path) if cfg_path else {}
    overrides = _load_yaml(ov_path) if ov_path else {}
    effective = _deep_merge(cfg, overrides) if overrides else cfg
    fut = ((effective.get("trading") or {}).get("futures_paper") or {})
    breaker = ((effective.get("trading") or {}).get("circuit_breaker") or {})
    replace = ((effective.get("trading") or {}).get("replace_when_full") or {})
    max_open = int(fut.get("max_open_positions", 5))

    print(f"=== db {db_path}")
    print(f"=== config {cfg_path} overrides {ov_path}")
    print(f"=== max_open_positions {max_open}")
    print(f"=== replace_when_full {json.dumps(replace, ensure_ascii=False)}")
    print(f"=== circuit_breaker {json.dumps(breaker, ensure_ascii=False)}")
    print(
        "=== short modes",
        ((fut.get("open_triggers") or {}).get("short") or {}).get("modes"),
    )
    print(
        "=== long modes",
        ((fut.get("open_triggers") or {}).get("long") or {}).get("modes"),
    )

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    def rows(sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    now = datetime.now(UTC)
    print(f"=== now UTC {now.isoformat()} SH {now.astimezone(SH).isoformat()}")

    local_open = rows(
        """SELECT id, symbol, market, position_side, entry_price, quantity,
                  margin_usdt, entry_time, run_id, exchange, status
           FROM positions WHERE status='open' ORDER BY id"""
    )
    print(f"\n=== local open positions {len(local_open)}")
    for p in local_open:
        print(
            f"  #{p['id']} {p['symbol']} {p.get('position_side')} "
            f"qty={p['quantity']} px={p['entry_price']} "
            f"entry={p['entry_time']} run={p.get('run_id')} mkt={p.get('market')}"
        )

    # Exchange positions (demo/live)
    exch_open: list[dict[str, Any]] = []
    try:
        from trading.exchange_balances import fetch_futures_position_risk

        raw = fetch_futures_position_risk(effective)
        if raw is None:
            print("\n=== exchange positionRisk unavailable")
        else:
            for row in raw if isinstance(raw, list) else []:
                amt = float(row.get("positionAmt") or 0)
                if abs(amt) <= 0:
                    continue
                exch_open.append(row)
            print(f"\n=== exchange open positions {len(exch_open)}")
            for row in exch_open:
                amt = float(row.get("positionAmt") or 0)
                side = str(row.get("positionSide") or "BOTH")
                if side == "BOTH":
                    side = "LONG" if amt > 0 else "SHORT"
                mark = float(row.get("markPrice") or 0)
                entry = float(row.get("entryPrice") or 0)
                upnl = float(row.get("unRealizedProfit") or 0)
                notional = abs(amt) * (mark or entry)
                print(
                    f"  {row.get('symbol')} {side} amt={amt} entry={entry} "
                    f"mark={mark} notional={notional:.1f} uPnL={upnl:.2f}"
                )
            print(
                f"=== LIMIT CHECK exchange={len(exch_open)} local={len(local_open)} "
                f"max_open={max_open} "
                f"{'EXCEEDED' if max(len(exch_open), len(local_open)) > max_open else 'ok'}"
            )
    except Exception as exc:
        print(f"\n=== exchange positionRisk failed: {exc}")

    # Reconstruct concurrent peak from positions table (last 10 days)
    lookback = now - timedelta(days=10)
    pos_rows = rows(
        """SELECT id, symbol, position_side, entry_time, exit_time, status, market
           FROM positions WHERE market='usdt_m'"""
    )
    events: list[tuple[datetime, int, int]] = []
    for p in pos_rows:
        et = _parse_ts(p.get("entry_time"))
        xt = _parse_ts(p.get("exit_time")) if p.get("status") != "open" else None
        if et is None:
            continue
        if xt is None and p.get("status") == "open":
            xt = now
        if xt is None:
            continue
        if xt < lookback:
            continue
        events.append((et, 1, int(p["id"])))
        events.append((xt, -1, int(p["id"])))
    events.sort(key=lambda x: (x[0], x[1]))  # close (-1) before open (+1) at same ts
    cur = 0
    peak = 0
    peak_at: datetime | None = None
    over_samples: list[tuple[str, int]] = []
    for ts, delta, _pid in events:
        cur += delta
        if cur > peak:
            peak = cur
            peak_at = ts
        if cur > max_open and ts >= lookback:
            over_samples.append((ts.astimezone(SH).isoformat(), cur))
    print(f"\n=== reconstructed concurrent peak last 10d: {peak} at {peak_at}")
    if over_samples:
        print(f"=== over-limit samples ({len(over_samples)}), last 20:")
        for s in over_samples[-20:]:
            print(" ", s)
    else:
        print("=== no reconstructed over-limit vs current max_open")

    # Daily closed PnL last 10 Shanghai days
    print("\n=== closed futures trips last 10d (exit_time)")
    closed = rows(
        """SELECT id, symbol, position_side, entry_time, exit_time, entry_price,
                  quantity, margin_usdt
           FROM positions
           WHERE market='usdt_m' AND status!='open' AND exit_time IS NOT NULL
           ORDER BY exit_time DESC"""
    )
    trades = rows(
        """SELECT id, symbol, side, alert_type, score, price, quantity, cost_usdt,
                  fee_usdt, pnl_usdt, pnl_pct, position_id, signal_time, mode
           FROM trade_records
           WHERE market='usdt_m'
           ORDER BY id DESC LIMIT 4000"""
    )
    close_by_pos: dict[int, dict] = {}
    open_by_pos: dict[int, dict] = {}
    for t in trades:
        pid = t.get("position_id")
        if pid is None:
            continue
        pid = int(pid)
        side = str(t.get("side") or "")
        if side in ("sell", "close_long", "close_short") and pid not in close_by_pos:
            close_by_pos[pid] = t
        if side in ("buy", "open_long", "open_short") and pid not in open_by_pos:
            open_by_pos[pid] = t

    by_day: dict[str, dict[str, float]] = defaultdict(
        lambda: {"n": 0, "wins": 0, "pnl": 0.0, "fees": 0.0}
    )
    by_type: dict[str, dict[str, float]] = defaultdict(
        lambda: {"n": 0, "wins": 0, "pnl": 0.0}
    )
    by_side: dict[str, dict[str, float]] = defaultdict(
        lambda: {"n": 0, "wins": 0, "pnl": 0.0}
    )
    recent_trips: list[dict[str, Any]] = []
    for p in closed:
        xt = _parse_ts(p.get("exit_time"))
        if xt is None or xt < lookback:
            continue
        pid = int(p["id"])
        ct = close_by_pos.get(pid) or {}
        ot = open_by_pos.get(pid) or {}
        pnl = float(ct.get("pnl_usdt") or 0)
        fee = float(ct.get("fee_usdt") or 0) + float(ot.get("fee_usdt") or 0)
        day = _shanghai_day(xt)
        by_day[day]["n"] += 1
        by_day[day]["pnl"] += pnl
        by_day[day]["fees"] += fee
        if pnl > 0:
            by_day[day]["wins"] += 1
        at = str(ot.get("alert_type") or ct.get("alert_type") or "?")
        by_type[at]["n"] += 1
        by_type[at]["pnl"] += pnl
        if pnl > 0:
            by_type[at]["wins"] += 1
        side = str(p.get("position_side") or "?")
        by_side[side]["n"] += 1
        by_side[side]["pnl"] += pnl
        if pnl > 0:
            by_side[side]["wins"] += 1
        recent_trips.append(
            {
                "id": pid,
                "symbol": p["symbol"],
                "side": side,
                "exit": xt.astimezone(SH).strftime("%m-%d %H:%M"),
                "pnl": round(pnl, 2),
                "pnl_pct": ct.get("pnl_pct"),
                "open_type": at,
                "close_type": ct.get("alert_type"),
                "score": ot.get("score"),
            }
        )

    print("day        n  wins   wr%     pnl     fees")
    tot_n = tot_w = 0
    tot_pnl = tot_fee = 0.0
    for day in sorted(by_day):
        d = by_day[day]
        wr = (d["wins"] / d["n"] * 100) if d["n"] else 0
        print(
            f"{day}  {int(d['n']):3d}  {int(d['wins']):4d}  {wr:5.1f}  "
            f"{d['pnl']:+8.2f}  {d['fees']:7.2f}"
        )
        tot_n += int(d["n"])
        tot_w += int(d["wins"])
        tot_pnl += d["pnl"]
        tot_fee += d["fees"]
    wr = (tot_w / tot_n * 100) if tot_n else 0
    print(f"TOTAL      {tot_n:3d}  {tot_w:4d}  {wr:5.1f}  {tot_pnl:+8.2f}  {tot_fee:7.2f}")

    print("\n=== by open alert_type")
    for at, d in sorted(by_type.items(), key=lambda kv: kv[1]["pnl"]):
        wr = (d["wins"] / d["n"] * 100) if d["n"] else 0
        print(f"  {at:24s} n={int(d['n']):3d} wr={wr:5.1f}% pnl={d['pnl']:+8.2f}")

    print("\n=== by side")
    for side, d in sorted(by_side.items()):
        wr = (d["wins"] / d["n"] * 100) if d["n"] else 0
        print(f"  {side:8s} n={int(d['n']):3d} wr={wr:5.1f}% pnl={d['pnl']:+8.2f}")

    print("\n=== worst 15 trips")
    for t in sorted(recent_trips, key=lambda x: x["pnl"])[:15]:
        print(
            f"  {t['exit']} {t['symbol']:16s} {t['side']:5s} {t['pnl']:+7.2f} "
            f"open={t['open_type']} close={t['close_type']} score={t['score']}"
        )
    print("\n=== best 8 trips")
    for t in sorted(recent_trips, key=lambda x: x["pnl"], reverse=True)[:8]:
        print(
            f"  {t['exit']} {t['symbol']:16s} {t['side']:5s} {t['pnl']:+7.2f} "
            f"open={t['open_type']} close={t['close_type']} score={t['score']}"
        )

    # strategy_events skip reasons
    try:
        skips = rows(
            """SELECT reason, COUNT(*) AS n FROM strategy_events
               WHERE event_type='open_skip' AND event_time >= ?
               GROUP BY reason ORDER BY n DESC LIMIT 20""",
            (lookback.isoformat(),),
        )
        print("\n=== open_skip reasons last 10d")
        for r in skips:
            print(f"  {r['n']:5d}  {r['reason']}")
    except Exception as exc:
        print(f"\n=== strategy_events skip query failed: {exc}")

    # runtime breaker
    try:
        rt = rows("SELECT key, value_json, updated_at FROM runtime_state")
        print("\n=== runtime_state keys", [r["key"] for r in rt if not str(r["key"]).startswith(("partial_tp:", "patrol_hold_log:", "pos_meta:"))])
        for r in rt:
            key = str(r["key"])
            if key in ("monitor_stats", "circuit_breaker:notified") or "pause" in key or "breaker" in key:
                print(" ", key, str(r["value_json"])[:800], r["updated_at"])
    except Exception as exc:
        print("runtime_state failed", exc)

    # breaker eval
    try:
        from core.circuit_breaker import evaluate_breaker

        st = evaluate_breaker(conn, effective, run_id="live", now=now)
        print("\n=== breaker", json.dumps(st.to_dict(), ensure_ascii=False, default=str))
    except Exception as exc:
        print("breaker eval failed", exc)

    # open counts by hour last 3 days
    print("\n=== opens per Shanghai hour last 3d")
    opens_3d = [
        p
        for p in pos_rows
        if (_parse_ts(p.get("entry_time")) or datetime.min.replace(tzinfo=UTC))
        >= now - timedelta(days=3)
    ]
    hour_c: Counter[str] = Counter()
    for p in opens_3d:
        et = _parse_ts(p.get("entry_time"))
        if et:
            hour_c[et.astimezone(SH).strftime("%m-%d %H")] += 1
    for h in sorted(hour_c):
        print(f"  {h}  +{hour_c[h]}")

    # Who recorded the currently open book: bot trades vs reconcile-only mirror
    print("\n=== open position provenance")
    open_ids = [int(p["id"]) for p in local_open if str(p.get("market") or "") == "usdt_m"]
    for p in local_open:
        if str(p.get("market") or "") != "usdt_m":
            continue
        pid = int(p["id"])
        trades = rows(
            """SELECT id, side, alert_type, order_no, price, quantity, signal_time, exchange_order_id
               FROM trade_records WHERE position_id=? ORDER BY id""",
            (pid,),
        )
        ev = rows(
            """SELECT event_type, alert_type, reason, event_time
               FROM strategy_events
               WHERE position_id=? OR (symbol=? AND event_time>=?)
               ORDER BY id DESC LIMIT 6""",
            (pid, p["symbol"], str(p.get("entry_time") or "")),
        )
        trade_s = (
            "; ".join(
                f"{t.get('side')}/{t.get('alert_type')}/{t.get('order_no')}"
                for t in trades
            )
            or "NO_TRADE"
        )
        ev_s = (
            "; ".join(
                f"{e.get('event_type')}:{e.get('alert_type') or ''}:{str(e.get('reason') or '')[:40]}"
                for e in ev
            )
            or "NO_EVENT"
        )
        print(f"  #{pid} {p['symbol']} entry={p.get('entry_time')} trades=[{trade_s}] events=[{ev_s}]")

    try:
        fails = rows(
            """SELECT event_type, COUNT(*) AS n FROM strategy_events
               WHERE event_time >= ? AND event_type IN ('open','open_fail','open_skip')
               GROUP BY event_type""",
            ((now - timedelta(days=3)).isoformat(),),
        )
        print("\n=== strategy open events last 3d", {r["event_type"]: r["n"] for r in fails})
        recent_fail = rows(
            """SELECT event_time, symbol, side, alert_type, reason
               FROM strategy_events
               WHERE event_type='open_fail' AND event_time >= ?
               ORDER BY id DESC LIMIT 25""",
            ((now - timedelta(days=3)).isoformat(),),
        )
        print("=== recent open_fail")
        for r in recent_fail:
            print(
                f"  {r['event_time']} {r['symbol']} {r['side']} {r['alert_type']} {r['reason']}"
            )
        recent_open = rows(
            """SELECT event_time, symbol, side, alert_type, reason
               FROM strategy_events
               WHERE event_type='open' AND event_time >= ?
               ORDER BY id DESC LIMIT 15""",
            ((now - timedelta(days=3)).isoformat(),),
        )
        print("=== recent open events")
        for r in recent_open:
            print(
                f"  {r['event_time']} {r['symbol']} {r['side']} {r['alert_type']} {str(r['reason'] or '')[:80]}"
            )
    except Exception as exc:
        print("strategy open event query failed", exc)

    print("\n=== done")


if __name__ == "__main__":
    main()
