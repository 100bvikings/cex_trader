#!/usr/bin/env python3
"""VPS 诊断：今日币安合约开仓为何多为亏损。"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SH = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc

DB_CANDIDATES = [
    Path("/app/data/trades.db"),
    Path("/app/data/trading.db"),
    Path("data/trades.db"),
    Path("data/trading.db"),
]

OPEN_SIDES = {"buy", "open_long", "open_short"}
CLOSE_SIDES = {"sell", "close_long", "close_short"}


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
        return dt
    except Exception:
        return None


def _today_bounds_utc() -> tuple[datetime, datetime, str]:
    now_sh = datetime.now(SH)
    start_sh = now_sh.replace(hour=0, minute=0, second=0, microsecond=0)
    end_sh = start_sh + timedelta(days=1)
    return start_sh.astimezone(UTC), end_sh.astimezone(UTC), start_sh.strftime("%Y-%m-%d")


def main() -> None:
    db_path = next((p for p in DB_CANDIDATES if p.exists()), None)
    if db_path is None:
        raise SystemExit(f"NO_DB {[str(p) for p in DB_CANDIDATES]}")

    start_utc, end_utc, day_sh = _today_bounds_utc()
    print(f"=== db {db_path}")
    print(f"=== Shanghai day {day_sh}")
    print(f"=== UTC window {start_utc.isoformat()} .. {end_utc.isoformat()}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    def rows(sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    cols = {r["name"] for r in rows("PRAGMA table_info(trade_records)")}
    print("trade_records cols sample:", sorted(cols)[:25], "...")

    # Pull recent futures fills (wider window so opens yesterday closed today still pair)
    lookback = start_utc - timedelta(days=2)
    trades = rows(
        """
        SELECT id, mode, market, side, symbol, alert_type, alert_level, score,
               price, quantity, cost_usdt, fee_usdt, pnl_usdt, pnl_pct,
               position_id, signal_time, exchange_order_id, client_order_id,
               score_breakdown, run_id, exchange
        FROM trade_records
        WHERE LOWER(COALESCE(market,'')) IN ('usdt_m','futures','perp')
          AND mode IN ('binance_demo','live','live_futures','venue','paper')
          AND signal_time IS NOT NULL
          AND signal_time >= ?
        ORDER BY signal_time ASC, id ASC
        """,
        (lookback.isoformat(),),
    )
    # Fallback if market labels differ
    if not trades:
        trades = rows(
            """
            SELECT id, mode, market, side, symbol, alert_type, alert_level, score,
                   price, quantity, cost_usdt, fee_usdt, pnl_usdt, pnl_pct,
                   position_id, signal_time, exchange_order_id, client_order_id,
                   score_breakdown, run_id, exchange
            FROM trade_records
            WHERE side IN ('open_long','open_short','close_long','close_short')
              AND signal_time IS NOT NULL
              AND signal_time >= ?
            ORDER BY signal_time ASC, id ASC
            """,
            (lookback.isoformat(),),
        )

    print(f"=== futures-ish trades since lookback: {len(trades)}")

    # Filter exchange if column present
    binance_trades = []
    for t in trades:
        ex = str(t.get("exchange") or "binance").lower()
        if ex in ("", "binance", "none", "null"):
            binance_trades.append(t)
    trades = binance_trades
    print(f"=== after exchange filter: {len(trades)}")

    today_opens = []
    today_closes = []
    for t in trades:
        ts = _parse_ts(t.get("signal_time"))
        if ts is None:
            continue
        side = str(t.get("side") or "").lower()
        if start_utc <= ts < end_utc:
            if side in OPEN_SIDES:
                today_opens.append((ts, t))
            if side in CLOSE_SIDES:
                today_closes.append((ts, t))

    print(f"\n=== TODAY opens: {len(today_opens)}  closes: {len(today_closes)}")

    open_by_type = Counter()
    open_by_level = Counter()
    open_scores: list[float] = []
    for _, t in today_opens:
        open_by_type[str(t.get("alert_type") or "?")] += 1
        open_by_level[str(t.get("alert_level") or "?")] += 1
        try:
            if t.get("score") is not None:
                open_scores.append(float(t["score"]))
        except (TypeError, ValueError):
            pass
    print("open alert_type:", dict(open_by_type))
    print("open alert_level:", dict(open_by_level))
    if open_scores:
        print(
            f"open score min/avg/max: "
            f"{min(open_scores):.1f}/{sum(open_scores)/len(open_scores):.1f}/{max(open_scores):.1f}"
        )

    # Pair by position_id
    by_pos: dict[Any, list[dict]] = defaultdict(list)
    for t in trades:
        by_pos[t.get("position_id")].append(t)

    closed_today: list[dict] = []
    still_open_today: list[dict] = []

    for pid, ts_list in by_pos.items():
        opens = [x for x in ts_list if str(x.get("side") or "").lower() in OPEN_SIDES]
        closes = [x for x in ts_list if str(x.get("side") or "").lower() in CLOSE_SIDES]
        if not opens:
            continue
        o = opens[0]
        o_ts = _parse_ts(o.get("signal_time"))
        # Focus: opened today OR closed today
        c = closes[-1] if closes else None
        c_ts = _parse_ts(c.get("signal_time")) if c else None
        opened_today = o_ts and start_utc <= o_ts < end_utc
        closed_today_flag = c_ts and start_utc <= c_ts < end_utc
        if not (opened_today or closed_today_flag):
            continue

        entry = float(o.get("price") or 0)
        side = str(o.get("side") or "").lower()
        direction = "SHORT" if "short" in side else "LONG"
        pnl = None
        pnl_pct = None
        exit_px = None
        hold_h = None
        close_type = None
        if c:
            exit_px = float(c.get("price") or 0)
            try:
                pnl = float(c["pnl_usdt"]) if c.get("pnl_usdt") is not None else None
            except (TypeError, ValueError):
                pnl = None
            try:
                pnl_pct = float(c["pnl_pct"]) if c.get("pnl_pct") is not None else None
            except (TypeError, ValueError):
                pnl_pct = None
            if pnl is None and entry > 0 and exit_px > 0:
                qty = float(o.get("quantity") or 0)
                if direction == "SHORT":
                    pnl = (entry - exit_px) * qty
                    pnl_pct = (entry - exit_px) / entry * 100
                else:
                    pnl = (exit_px - entry) * qty
                    pnl_pct = (exit_px - entry) / entry * 100
            if o_ts and c_ts:
                hold_h = round((c_ts - o_ts).total_seconds() / 3600, 2)
            close_type = c.get("alert_type")

        row = {
            "position_id": pid,
            "symbol": o.get("symbol"),
            "direction": direction,
            "alert_type": o.get("alert_type"),
            "alert_level": o.get("alert_level"),
            "score": o.get("score"),
            "entry": entry,
            "exit": exit_px,
            "open_at": o_ts.astimezone(SH).isoformat() if o_ts else None,
            "close_at": c_ts.astimezone(SH).isoformat() if c_ts else None,
            "hold_h": hold_h,
            "pnl_usdt": round(pnl, 4) if pnl is not None else None,
            "pnl_pct": round(pnl_pct, 3) if pnl_pct is not None else None,
            "close_alert_type": close_type,
            "opened_today": bool(opened_today),
            "closed_today": bool(closed_today_flag),
            "mode": o.get("mode"),
            "breakdown": (str(o.get("score_breakdown") or "")[:220] or None),
        }
        if c:
            closed_today.append(row)
        elif opened_today:
            still_open_today.append(row)

    # Prefer closed with close today; also show opened today still open
    closed_focus = [r for r in closed_today if r["closed_today"] or r["opened_today"]]
    wins = [r for r in closed_focus if (r["pnl_usdt"] or 0) > 0]
    losses = [r for r in closed_focus if (r["pnl_usdt"] or 0) < 0]
    flats = [r for r in closed_focus if (r["pnl_usdt"] or 0) == 0]

    def _sum(xs: list[dict]) -> float:
        return round(sum(float(x["pnl_usdt"] or 0) for x in xs), 2)

    print("\n=== CLOSED (opened or closed today) summary")
    print(
        f"n={len(closed_focus)} wins={len(wins)} losses={len(losses)} flat={len(flats)} "
        f"pnl_sum={_sum(closed_focus)} win_pnl={_sum(wins)} loss_pnl={_sum(losses)}"
    )

    by_open_type = Counter(str(r.get("alert_type") or "?") for r in closed_focus)
    loss_by_open_type = Counter(
        str(r.get("alert_type") or "?") for r in losses
    )
    by_close_type = Counter(str(r.get("close_alert_type") or "?") for r in closed_focus)
    loss_by_close = Counter(str(r.get("close_alert_type") or "?") for r in losses)
    by_dir = Counter(str(r.get("direction") or "?") for r in closed_focus)
    loss_by_dir = Counter(str(r.get("direction") or "?") for r in losses)
    print("by open alert_type:", dict(by_open_type), "losses:", dict(loss_by_open_type))
    print("by close alert_type:", dict(by_close_type), "losses:", dict(loss_by_close))
    print("by direction:", dict(by_dir), "losses:", dict(loss_by_dir))

    hold_loss = [r["hold_h"] for r in losses if r.get("hold_h") is not None]
    if hold_loss:
        print(
            f"loss hold_h min/avg/max: "
            f"{min(hold_loss):.2f}/{sum(hold_loss)/len(hold_loss):.2f}/{max(hold_loss):.2f}"
        )

    print("\n=== LOSS trades detail (worst first)")
    for r in sorted(losses, key=lambda x: float(x["pnl_usdt"] or 0))[:40]:
        print(
            f"  {r['open_at']} {r['symbol']} {r['direction']} "
            f"open={r['alert_type']}/{r['alert_level']} score={r['score']} "
            f"entry={r['entry']} exit={r['exit']} hold={r['hold_h']}h "
            f"pnl={r['pnl_usdt']} ({r['pnl_pct']}%) close={r['close_alert_type']}"
        )
        if r.get("breakdown"):
            print(f"    breakdown={r['breakdown']}")

    print("\n=== WIN trades detail")
    for r in sorted(wins, key=lambda x: float(x["pnl_usdt"] or 0), reverse=True)[:20]:
        print(
            f"  {r['open_at']} {r['symbol']} {r['direction']} "
            f"open={r['alert_type']}/{r['alert_level']} score={r['score']} "
            f"entry={r['entry']} exit={r['exit']} hold={r['hold_h']}h "
            f"pnl={r['pnl_usdt']} ({r['pnl_pct']}%) close={r['close_alert_type']}"
        )

    print(f"\n=== STILL OPEN (opened today): {len(still_open_today)}")
    for r in still_open_today[:30]:
        print(
            f"  {r['open_at']} {r['symbol']} {r['direction']} "
            f"open={r['alert_type']}/{r['alert_level']} score={r['score']} entry={r['entry']}"
        )

    # Strategy events if table exists
    tables = {r["name"] for r in rows("SELECT name FROM sqlite_master WHERE type='table'")}
    if "strategy_events" in tables:
        print("\n=== strategy_events today (sample)")
        try:
            ev_cols = [r["name"] for r in rows("PRAGMA table_info(strategy_events)")]
            print("strategy_events cols:", ev_cols)
            ts_col = next(
                (c for c in ("created_at", "timestamp", "ts", "event_time", "time") if c in ev_cols),
                None,
            )
            if ts_col:
                evs = rows(
                    f"""
                    SELECT * FROM strategy_events
                    WHERE {ts_col} >= ? AND {ts_col} < ?
                    ORDER BY rowid DESC LIMIT 40
                    """,
                    (start_utc.isoformat(), end_utc.isoformat()),
                )
            else:
                evs = rows("SELECT * FROM strategy_events ORDER BY rowid DESC LIMIT 20")
            for e in evs[:40]:
                print(" ", {k: e[k] for k in list(e.keys())[:12]})
        except Exception as exc:
            print("strategy_events read fail:", exc)

    # Config knobs snapshot from file if present
    for cfg_path in (Path("/app/config.yaml"), Path("config.yaml")):
        if cfg_path.exists():
            print(f"\n=== config snippet from {cfg_path}")
            try:
                import yaml  # type: ignore

                cfg = yaml.safe_load(cfg_path.read_text()) or {}
                fp = ((cfg.get("trading") or {}).get("futures_paper") or {})
                print("open_triggers:", json.dumps(fp.get("open_triggers"), ensure_ascii=False)[:800])
                print("risk:", json.dumps(fp.get("risk"), ensure_ascii=False)[:500])
                pm = ((cfg.get("profit_management") or {}).get("futures") or {})
                print("profit_management.futures:", json.dumps(pm, ensure_ascii=False)[:800])
            except Exception as exc:
                print("config read fail:", exc)
            break

    print("\n=== done")


if __name__ == "__main__":
    main()
