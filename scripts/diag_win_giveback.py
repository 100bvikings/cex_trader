#!/usr/bin/env python3
"""VPS one-shot: 盈利单是否锁够？过早平仓 / 放盈利空间诊断。"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_CANDIDATES = [
    Path("/app/data/trades.db"),
    Path("/app/data/trading.db"),
    Path("data/trades.db"),
    Path("data/trading.db"),
]

TP1_OLD = 4.0
TP1_NEW = 2.0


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
            return datetime.fromtimestamp(n, tz=timezone.utc)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _fetch_klines(symbol: str, interval: str, start_ms: int, end_ms: int) -> list[list[Any]]:
    out: list[list[Any]] = []
    cursor = start_ms
    while cursor < end_ms and len(out) < 1500:
        qs = (
            f"symbol={symbol}&interval={interval}&startTime={cursor}"
            f"&endTime={end_ms}&limit=1500"
        )
        url = f"https://fapi.binance.com/fapi/v1/klines?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": "cex-diag/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                batch = json.loads(resp.read().decode())
        except Exception as exc:
            print(f"  kline fail {symbol}: {exc}")
            break
        if not batch:
            break
        out.extend(batch)
        last_open = int(batch[-1][0])
        nxt = last_open + 1
        if nxt <= cursor:
            break
        cursor = nxt
        if len(batch) < 1500:
            break
        time.sleep(0.05)
    return out


def _mfe_mae(side: str, entry: float, klines: list[list[Any]]) -> dict[str, float]:
    if entry <= 0 or not klines:
        return {"mfe_pct": 0.0, "mae_pct": 0.0, "peak": entry, "trough": entry}
    highs = [float(k[2]) for k in klines]
    lows = [float(k[3]) for k in klines]
    peak = max(highs)
    trough = min(lows)
    if side == "SHORT":
        mfe = (entry - trough) / entry * 100
        mae = (peak - entry) / entry * 100
    else:
        mfe = (peak - entry) / entry * 100
        mae = (entry - trough) / entry * 100
    return {"mfe_pct": round(mfe, 2), "mae_pct": round(mae, 2), "peak": peak, "trough": trough}


def main() -> None:
    db_path = next((p for p in DB_CANDIDATES if p.exists()), None)
    if db_path is None:
        raise SystemExit(f"NO_DB {[str(p) for p in DB_CANDIDATES]}")
    print("=== db", db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    def rows(sql: str, args=()):
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    # 调试：成交侧分布
    print("\n=== debug close aggregates")
    for r in rows(
        """
        SELECT side, COUNT(*) n,
               SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) wins,
               SUM(CASE WHEN pnl_usdt<=0 THEN 1 ELSE 0 END) losses,
               ROUND(SUM(COALESCE(pnl_usdt,0)),2) net
        FROM trade_records
        WHERE market='usdt_m'
          AND side IN ('close_long','close_short','sell')
          AND mode IN ('binance_demo','live','live_futures','venue','paper')
        GROUP BY side
        """
    ):
        print(" ", r)

    print("\n=== debug modes on usdt_m closes")
    for r in rows(
        """
        SELECT mode, COUNT(*) n,
               SUM(CASE WHEN pnl_usdt>0 THEN 1 ELSE 0 END) pos_legs,
               ROUND(SUM(COALESCE(pnl_usdt,0)),2) net
        FROM trade_records
        WHERE market='usdt_m' AND side LIKE 'close%'
        GROUP BY mode ORDER BY n DESC
        """
    ):
        print(" ", r)

    closes = rows(
        """
        SELECT id, symbol, side, alert_type, alert_level, score, price, quantity,
               cost_usdt, fee_usdt, pnl_usdt, pnl_pct, position_id, signal_time,
               exchange_order_id, mode, exchange
        FROM trade_records
        WHERE market='usdt_m'
          AND side IN ('close_long','close_short')
          AND pnl_usdt IS NOT NULL
          AND mode IN ('binance_demo','live','live_futures','venue')
        ORDER BY signal_time ASC, id ASC
        """
    )
    print(f"\n=== futures closes={len(closes)}")
    pos_legs = [c for c in closes if float(c.get("pnl_usdt") or 0) > 0]
    print(f"=== profitable close legs={len(pos_legs)} sum={sum(float(c['pnl_usdt']) for c in pos_legs):+.1f}U")

    # 全部相关开仓（不要求 exchange_order_id）
    opens = rows(
        """
        SELECT id, symbol, side, alert_type, alert_level, score, price, quantity,
               cost_usdt, fee_usdt, position_id, signal_time, exchange_order_id,
               score_breakdown, mode
        FROM trade_records
        WHERE market='usdt_m'
          AND side IN ('buy','open_long','open_short')
        ORDER BY signal_time ASC, id ASC
        """
    )
    opens_by_pos: dict[Any, list] = defaultdict(list)
    for o in opens:
        opens_by_pos[o.get("position_id")].append(o)
    print(f"=== opens={len(opens)} distinct_pos={len(opens_by_pos)}")

    pos_meta: dict[Any, dict] = {}
    try:
        for p in rows(
            """
            SELECT id, symbol, status, entry_price, peak_price, trough_price,
                   entry_time, exit_time, position_side, margin_usdt, leverage,
                   quantity
            FROM positions WHERE market='usdt_m'
            """
        ):
            pos_meta[p["id"]] = p
        print(f"=== positions usdt_m={len(pos_meta)}")
    except Exception as exc:
        print("positions skip:", exc)

    by_pos: dict[Any, list] = defaultdict(list)
    for c in closes:
        by_pos[c.get("position_id")].append(c)

    null_pos = sum(1 for c in closes if c.get("position_id") is None)
    print(f"=== closes missing position_id={null_pos}")

    roundtrips: list[dict[str, Any]] = []
    for pid, cs in by_pos.items():
        if pid is None:
            continue
        net = sum(float(x.get("pnl_usdt") or 0) for x in cs)
        os_ = opens_by_pos.get(pid) or []
        meta = pos_meta.get(pid) or {}

        # 入场价：开仓成交 > positions 表
        entry = 0.0
        entry_ts = None
        side = "LONG"
        score = None
        open_type = None
        if os_:
            o0 = os_[0]
            entry = float(o0.get("price") or 0)
            entry_ts = _parse_ts(o0.get("signal_time"))
            score = o0.get("score")
            open_type = o0.get("alert_type")
            if "short" in str(o0.get("side") or "").lower():
                side = "SHORT"
        if entry <= 0 and meta:
            entry = float(meta.get("entry_price") or 0)
            entry_ts = entry_ts or _parse_ts(meta.get("entry_time"))
            side = str(meta.get("position_side") or side).upper()
            if side not in ("LONG", "SHORT"):
                side = "LONG"
        if entry <= 0:
            # 从首笔平仓反推不可靠，跳过 MFE 但仍记结构
            entry = 0.0
        if str(cs[-1].get("side") or "").endswith("short"):
            side = "SHORT"

        exit_ts = max((_parse_ts(c.get("signal_time")) for c in cs), default=None)
        hold_h = None
        if entry_ts and exit_ts:
            hold_h = round((exit_ts - entry_ts).total_seconds() / 3600, 2)
        types = [str(c.get("alert_type") or "") for c in cs]
        has_partial = any(("PARTIAL" in t) or ("SPIKE" in t) for t in types)
        first_partial_ts = None
        first_partial_px = None
        for c in cs:
            t = str(c.get("alert_type") or "")
            if "PARTIAL" in t or "SPIKE" in t:
                first_partial_ts = _parse_ts(c.get("signal_time"))
                first_partial_px = float(c.get("price") or 0)
                break
        qty_sum = sum(float(c.get("quantity") or 0) for c in cs)
        exit_px = (
            sum(float(c.get("price") or 0) * float(c.get("quantity") or 0) for c in cs) / qty_sum
            if qty_sum > 0
            else float(cs[-1].get("price") or 0)
        )
        realized_price_pct = 0.0
        if entry > 0 and exit_px > 0:
            realized_price_pct = (
                (entry - exit_px) / entry * 100 if side == "SHORT" else (exit_px - entry) / entry * 100
            )
        peak = float(meta.get("peak_price") or 0) or None
        trough = float(meta.get("trough_price") or 0) or None
        db_peak_pnl = None
        if entry > 0:
            if side == "SHORT" and trough:
                db_peak_pnl = (entry - trough) / entry * 100
            elif side == "LONG" and peak:
                db_peak_pnl = (peak - entry) / entry * 100

        # 分批腿盈利 vs 最终腿
        leg_pnls = [float(c.get("pnl_usdt") or 0) for c in cs]
        trim_pnl = sum(
            float(c.get("pnl_usdt") or 0)
            for c in cs
            if ("PARTIAL" in str(c.get("alert_type") or ""))
            or ("SPIKE" in str(c.get("alert_type") or ""))
        )
        final_pnl = sum(
            float(c.get("pnl_usdt") or 0)
            for c in cs
            if ("PARTIAL" not in str(c.get("alert_type") or ""))
            and ("SPIKE" not in str(c.get("alert_type") or ""))
        )

        roundtrips.append(
            {
                "position_id": pid,
                "symbol": (os_[0].get("symbol") if os_ else None)
                or meta.get("symbol")
                or cs[0].get("symbol"),
                "side": side,
                "score": score,
                "open_type": open_type,
                "entry": entry,
                "entry_ts": entry_ts,
                "exit_ts": exit_ts,
                "exit_px": exit_px,
                "hold_h": hold_h,
                "net_pnl": round(net, 2),
                "close_types": types,
                "has_partial": has_partial,
                "first_partial_ts": first_partial_ts,
                "first_partial_px": first_partial_px,
                "db_peak_pnl": round(db_peak_pnl, 2) if db_peak_pnl is not None else None,
                "realized_price_pct": round(realized_price_pct, 2),
                "n_closes": len(cs),
                "has_open": bool(os_),
                "trim_pnl": round(trim_pnl, 2),
                "final_pnl": round(final_pnl, 2),
                "max_leg": round(max(leg_pnls), 2) if leg_pnls else 0.0,
            }
        )

    wins = [r for r in roundtrips if r["net_pnl"] > 0]
    losses = [r for r in roundtrips if r["net_pnl"] <= 0]
    wins.sort(key=lambda r: r["net_pnl"], reverse=True)
    print(f"\n=== roundtrips={len(roundtrips)} wins={len(wins)} losses={len(losses)}")
    print(
        f"=== win sum={sum(r['net_pnl'] for r in wins):+.1f}U "
        f"loss sum={sum(r['net_pnl'] for r in losses):+.1f}U"
    )

    n = len(wins)
    n_partial = sum(1 for r in wins if r["has_partial"])
    print(
        f"\n=== WIN structure: PARTIAL/SPIKE={n_partial}/{n} "
        f"({(100 * n_partial / n) if n else 0:.0f}%)"
    )
    type_counts: dict[str, int] = defaultdict(int)
    for r in wins:
        for t in set(r["close_types"]):
            type_counts[t] += 1
    print("win positions containing alert_type:")
    for t, c in sorted(type_counts.items(), key=lambda kv: -kv[1]):
        print(f"  {t}: {c}")

    # 有分批但最终腿亏回去（赢家变小）
    giveback_wins = [
        r
        for r in wins
        if r["has_partial"] and r["final_pnl"] < 0 and r["trim_pnl"] > 0
    ]
    print(
        f"\n=== wins where trim>0 but final leg <0 (gave back on remainder): "
        f"{len(giveback_wins)}/{n}"
    )
    for r in sorted(giveback_wins, key=lambda x: x["final_pnl"])[:12]:
        print(
            f"  {r['symbol']} net={r['net_pnl']:+.1f} trim={r['trim_pnl']:+.1f} "
            f"final={r['final_pnl']:+.1f} types={r['close_types']}"
        )

    # 纯利润腿级别：PARTIAL/SPIKE 单独看是否过早
    print("\n=== TOP profitable close legs (not full roundtrip)")
    legs = sorted(pos_legs, key=lambda c: float(c["pnl_usdt"]), reverse=True)[:20]
    for c in legs:
        print(
            f"  #{c['id']} {c['signal_time']} {c['symbol']} {c['alert_type']} "
            f"pnl={float(c['pnl_usdt']):+.1f}U pct={c['pnl_pct']} "
            f"px={c['price']} pos={c['position_id']}"
        )

    # K 线深挖：净盈利 TOP + 分批后回吐样本
    sample = wins[:15]
    for r in giveback_wins[:8]:
        if r not in sample:
            sample.append(r)
    # 再加几笔「大分批腿」对应仓位
    for c in legs[:8]:
        pid = c.get("position_id")
        match = next((r for r in roundtrips if r["position_id"] == pid), None)
        if match and match not in sample:
            sample.append(match)

    print(f"\n=== kline MFE/giveback deep-dive n={len(sample)} (15m)")
    analyses: list[dict[str, Any]] = []
    for r in sample:
        if not r["entry_ts"] or not r["exit_ts"] or r["entry"] <= 0 or not r["symbol"]:
            print(f"  skip {r.get('symbol')} pid={r['position_id']} missing entry/exit")
            continue
        start_ms = int(r["entry_ts"].timestamp() * 1000) - 15 * 60_000
        hold_ms = int(r["exit_ts"].timestamp() * 1000)
        end_ms = hold_ms + 4 * 60 * 60_000
        kl_hold = _fetch_klines(r["symbol"], "15m", start_ms, hold_ms + 15 * 60_000)
        kl_ext = _fetch_klines(r["symbol"], "15m", hold_ms, end_ms)
        hold_stats = _mfe_mae(r["side"], r["entry"], kl_hold)
        post = _mfe_mae(r["side"], r["entry"], kl_ext) if kl_ext else {"mfe_pct": 0.0}
        mfe = hold_stats["mfe_pct"]
        realized = float(r["realized_price_pct"] or 0)
        capture = (realized / mfe * 100) if mfe > 0.2 else None

        # 第一笔分批后到完全平仓：价格相对入场还能冲多高
        post_partial_mfe = 0.0
        if r["first_partial_ts"] and kl_hold:
            t0 = int(r["first_partial_ts"].timestamp() * 1000)
            t1 = hold_ms
            slice_k = [k for k in kl_hold if t0 <= int(k[0]) <= t1]
            if slice_k:
                post_partial_mfe = _mfe_mae(r["side"], r["entry"], slice_k)["mfe_pct"]

        early = post["mfe_pct"] >= max(realized + 3.0, mfe + 1.5)
        leave = round(post["mfe_pct"] - realized, 2) if early else 0.0

        bucket = "ok_capture"
        if capture is not None and capture < 35 and mfe >= 5:
            bucket = "low_capture_high_mfe"
        elif early and leave >= 3:
            bucket = "early_exit_left_run"
        elif r["has_partial"] and post_partial_mfe >= realized + 4 and r["final_pnl"] < 0:
            bucket = "trimmed_then_remainder_stopped"
        elif r["has_partial"] and post_partial_mfe >= mfe * 0.9 and mfe >= 8:
            bucket = "trimmed_but_trend_continued"
        elif mfe < 3 and realized > 0:
            bucket = "small_scalp"

        row = {
            "symbol": r["symbol"],
            "side": r["side"],
            "net_pnl": r["net_pnl"],
            "trim_pnl": r["trim_pnl"],
            "final_pnl": r["final_pnl"],
            "hold_h": r["hold_h"],
            "score": r["score"],
            "realized_price_pct": realized,
            "mfe_pct": mfe,
            "mae_pct": hold_stats["mae_pct"],
            "capture_pct_of_mfe": round(capture, 1) if capture is not None else None,
            "post_exit_4h_mfe_pct": post["mfe_pct"],
            "post_partial_mfe_pct": post_partial_mfe,
            "leave_on_table_pct": leave,
            "early_exit": early,
            "bucket": bucket,
            "types": r["close_types"],
            "db_peak_pnl": r["db_peak_pnl"],
            "entry_ts": r["entry_ts"].isoformat(),
            "exit_ts": r["exit_ts"].isoformat(),
        }
        analyses.append(row)
        print(
            f"  {r['symbol']} {r['side']} net={r['net_pnl']:+.1f}U "
            f"(trim={r['trim_pnl']:+.1f}/final={r['final_pnl']:+.1f}) "
            f"hold={r['hold_h']}h score={r['score']} "
            f"px%={realized:+.2f} mfe={mfe:+.2f} cap={row['capture_pct_of_mfe']}% "
            f"post4h={post['mfe_pct']:+.2f} postPartialMFE={post_partial_mfe:+.2f} "
            f"bucket={bucket} types={','.join(r['close_types'][:5])}"
        )

    print("\n=== bucket counts (sample)")
    bc: dict[str, int] = defaultdict(int)
    for a in analyses:
        bc[a["bucket"]] += 1
    for k, v in sorted(bc.items(), key=lambda kv: -kv[1]):
        print(f"  {k}: {v}")

    if analyses:
        caps = [a["capture_pct_of_mfe"] for a in analyses if a["capture_pct_of_mfe"] is not None]
        mfes = [a["mfe_pct"] for a in analyses]
        reals = [a["realized_price_pct"] for a in analyses]
        posts = [a["post_exit_4h_mfe_pct"] for a in analyses]
        early_n = sum(1 for a in analyses if a["early_exit"])
        print("\n=== sample stats")
        print(
            f"  avg realized_px={sum(reals)/len(reals):+.2f}% "
            f"avg mfe={sum(mfes)/len(mfes):+.2f}% "
            f"avg capture={sum(caps)/len(caps) if caps else 0:.1f}% of MFE"
        )
        print(
            f"  early_exit={early_n}/{len(analyses)} "
            f"avg post4h_mfe={sum(posts)/len(posts):+.2f}%"
        )
        print(
            f"  MFE≥{TP1_OLD:g}%={sum(1 for a in analyses if a['mfe_pct']>=TP1_OLD)}/{len(analyses)} "
            f"MFE≥{TP1_NEW:g}%={sum(1 for a in analyses if a['mfe_pct']>=TP1_NEW)}/{len(analyses)}"
        )

    print("\n=== TOP 15 net wins")
    for r in wins[:15]:
        print(
            f"  {r['symbol']} {r['side']} {r['net_pnl']:+.1f}U "
            f"px%={r['realized_price_pct']:+.2f} hold={r['hold_h']}h "
            f"score={r['score']} open={r['open_type']} "
            f"trim={r['trim_pnl']:+.1f} final={r['final_pnl']:+.1f} "
            f"closes={r['close_types']} db_peak%={r['db_peak_pnl']} has_open={r['has_open']}"
        )

    pure = [r for r in wins if not r["has_partial"]]
    print(f"\n=== net wins WITHOUT partial/spike: {len(pure)}/{len(wins)}")
    for r in pure[:12]:
        print(
            f"  {r['symbol']} {r['net_pnl']:+.1f}U types={r['close_types']} "
            f"px%={r['realized_price_pct']:+.2f} hold={r['hold_h']}h"
        )

    # 开仓分数分布（盈利 vs 亏损）
    def _scores(xs):
        vals = [float(x["score"]) for x in xs if x.get("score") is not None]
        return vals

    ws, ls = _scores(wins), _scores(losses)
    if ws and ls:
        print(
            f"\n=== entry score avg win={sum(ws)/len(ws):.1f} "
            f"loss={sum(ls)/len(ls):.1f} (n_w={len(ws)} n_l={len(ls)})"
        )

    print("\n=== done")


if __name__ == "__main__":
    main()
