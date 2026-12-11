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

# 价格%阈值（与旧/新阶梯对照）
TP1_OLD = 4.0
TP1_NEW = 2.0
TP2 = 6.0
SPIKE_MIN = 2.0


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
    """公共合约 K 线（不依赖 Demo 权限）。"""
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
        except urllib.error.HTTPError as exc:
            print(f"  kline HTTP {exc.code} {symbol} {interval}")
            break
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


def _mfe_mae(
    side: str,
    entry: float,
    klines: list[list[Any]],
) -> dict[str, float]:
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
    return {
        "mfe_pct": round(mfe, 2),
        "mae_pct": round(mae, 2),
        "peak": peak,
        "trough": trough,
    }


def _path_after_first_partial(
    side: str,
    entry: float,
    first_partial_ts: datetime | None,
    exit_ts: datetime | None,
    klines: list[list[Any]],
) -> dict[str, float]:
    """第一笔分批后到完全平仓之间，价格还能走多远（放盈利空间）。"""
    if not first_partial_ts or not klines or entry <= 0:
        return {"post_partial_mfe_pct": 0.0, "post_partial_bars": 0}
    t0 = int(first_partial_ts.timestamp() * 1000)
    t1 = int(exit_ts.timestamp() * 1000) if exit_ts else 10**15
    slice_k = [k for k in klines if t0 <= int(k[0]) <= t1]
    if not slice_k:
        return {"post_partial_mfe_pct": 0.0, "post_partial_bars": 0}
    stats = _mfe_mae(side, entry, slice_k)
    return {
        "post_partial_mfe_pct": stats["mfe_pct"],
        "post_partial_bars": len(slice_k),
    }


def main() -> None:
    db_path = next((p for p in DB_CANDIDATES if p.exists()), None)
    if db_path is None:
        raise SystemExit(f"NO_DB {[str(p) for p in DB_CANDIDATES]}")
    print("=== db", db_path)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    def rows(sql: str, args=()):
        return [dict(r) for r in conn.execute(sql, args).fetchall()]

    # 合约平仓流水（有真实成交 id）
    closes = rows(
        """
        SELECT id, symbol, side, alert_type, alert_level, score, price, quantity,
               cost_usdt, fee_usdt, pnl_usdt, pnl_pct, position_id, signal_time,
               exchange_order_id, mode, exchange
        FROM trade_records
        WHERE mode IN ('binance_demo','live','live_futures','venue')
          AND market='usdt_m'
          AND side IN ('close_long','close_short')
          AND pnl_usdt IS NOT NULL
          AND exchange_order_id IS NOT NULL
          AND TRIM(CAST(exchange_order_id AS TEXT)) != ''
        ORDER BY signal_time DESC, id DESC
        LIMIT 800
        """
    )
    print(f"=== futures closes scanned={len(closes)}")

    by_pos: dict[Any, list[dict]] = defaultdict(list)
    for c in closes:
        by_pos[c.get("position_id")].append(c)

    # 配对开仓
    opens_by_pos: dict[Any, list[dict]] = {}
    pos_ids = [p for p in by_pos.keys() if p is not None]
    if pos_ids:
        qmarks = ",".join("?" * len(pos_ids))
        opens = rows(
            f"""
            SELECT id, symbol, side, alert_type, alert_level, score, price, quantity,
                   cost_usdt, fee_usdt, position_id, signal_time, exchange_order_id,
                   score_breakdown
            FROM trade_records
            WHERE position_id IN ({qmarks})
              AND side IN ('buy','open_long','open_short')
            ORDER BY signal_time ASC, id ASC
            """,
            tuple(pos_ids),
        )
        for o in opens:
            opens_by_pos.setdefault(o["position_id"], []).append(o)

    # positions 表极值
    pos_meta: dict[Any, dict] = {}
    try:
        if pos_ids:
            qmarks = ",".join("?" * len(pos_ids))
            for p in rows(
                f"""
                SELECT id, symbol, status, entry_price, peak_price, trough_price,
                       entry_time, exit_time, position_side, margin_usdt, leverage,
                       quantity
                FROM positions WHERE id IN ({qmarks})
                """,
                tuple(pos_ids),
            ):
                pos_meta[p["id"]] = p
    except Exception as exc:
        print("positions meta skip:", exc)

    # 聚合每仓净盈亏
    roundtrips: list[dict[str, Any]] = []
    for pid, cs in by_pos.items():
        net = sum(float(x.get("pnl_usdt") or 0) for x in cs)
        if net <= 0:
            continue
        os_ = opens_by_pos.get(pid) or []
        if not os_:
            continue
        o0 = os_[0]
        side = "SHORT" if "short" in str(o0.get("side") or "").lower() else "LONG"
        if str(cs[0].get("side") or "").endswith("short"):
            side = "SHORT"
        entry = float(o0.get("price") or 0)
        entry_ts = _parse_ts(o0.get("signal_time"))
        exit_ts = max((_parse_ts(c.get("signal_time")) for c in cs), default=None)
        hold_h = None
        if entry_ts and exit_ts:
            hold_h = round((exit_ts - entry_ts).total_seconds() / 3600, 2)
        types = [str(c.get("alert_type") or "") for c in sorted(cs, key=lambda x: x["id"])]
        has_partial = any("PARTIAL" in t or "SPIKE" in t for t in types)
        first_partial = None
        for c in sorted(cs, key=lambda x: x["id"]):
            t = str(c.get("alert_type") or "")
            if "PARTIAL" in t or "SPIKE" in t:
                first_partial = _parse_ts(c.get("signal_time"))
                break
        meta = pos_meta.get(pid) or {}
        peak = float(meta.get("peak_price") or 0) or None
        trough = float(meta.get("trough_price") or 0) or None
        db_peak_pnl = None
        if peak and entry > 0:
            if side == "SHORT" and trough:
                db_peak_pnl = (entry - trough) / entry * 100
            elif side == "LONG":
                db_peak_pnl = (peak - entry) / entry * 100
        # 加权均出场价
        qty_sum = sum(float(c.get("quantity") or 0) for c in cs)
        if qty_sum > 0:
            exit_px = sum(float(c.get("price") or 0) * float(c.get("quantity") or 0) for c in cs) / qty_sum
        else:
            exit_px = float(cs[0].get("price") or 0)
        if entry > 0:
            realized_price_pct = (
                (entry - exit_px) / entry * 100 if side == "SHORT" else (exit_px - entry) / entry * 100
            )
        else:
            realized_price_pct = 0.0
        roundtrips.append(
            {
                "position_id": pid,
                "symbol": o0.get("symbol"),
                "side": side,
                "score": o0.get("score"),
                "open_type": o0.get("alert_type"),
                "entry": entry,
                "entry_ts": entry_ts,
                "exit_ts": exit_ts,
                "exit_px": exit_px,
                "hold_h": hold_h,
                "net_pnl": round(net, 2),
                "close_types": types,
                "has_partial": has_partial,
                "first_partial_ts": first_partial,
                "db_peak_pnl": round(db_peak_pnl, 2) if db_peak_pnl is not None else None,
                "realized_price_pct": round(realized_price_pct, 2),
                "n_closes": len(cs),
                "margin": float(o0.get("cost_usdt") or meta.get("margin_usdt") or 0),
            }
        )

    roundtrips.sort(key=lambda r: r["net_pnl"], reverse=True)
    print(f"=== profitable roundtrips={len(roundtrips)}")

    # 结构统计（K 线前）
    n = len(roundtrips)
    n_partial = sum(1 for r in roundtrips if r["has_partial"])
    print(
        f"\n=== structure: with PARTIAL/SPIKE={n_partial}/{n} "
        f"({(100*n_partial/n if n else 0):.0f}%)"
    )
    type_counts: dict[str, int] = defaultdict(int)
    for r in roundtrips:
        for t in set(r["close_types"]):
            type_counts[t] += 1
    print("close alert_type coverage (positions containing type):")
    for t, c in sorted(type_counts.items(), key=lambda kv: -kv[1]):
        print(f"  {t}: {c}")

    # 取盈利 TOP + 中位样本做 K 线 MFE
    sample = roundtrips[:18]
    if len(roundtrips) > 25:
        mid = len(roundtrips) // 2
        for r in roundtrips[mid - 2 : mid + 3]:
            if r not in sample:
                sample.append(r)

    print(f"\n=== kline MFE/giveback deep-dive n={len(sample)} (15m)")
    analyses: list[dict[str, Any]] = []
    for r in sample:
        if not r["entry_ts"] or not r["exit_ts"] or r["entry"] <= 0:
            continue
        # 入场前 1 根到出场后 4h，看是否过早
        start_ms = int(r["entry_ts"].timestamp() * 1000) - 15 * 60_000
        end_ms = int(r["exit_ts"].timestamp() * 1000) + 4 * 60 * 60_000
        hold_ms = int(r["exit_ts"].timestamp() * 1000)
        kl_hold = _fetch_klines(r["symbol"], "15m", start_ms, hold_ms + 15 * 60_000)
        kl_ext = _fetch_klines(r["symbol"], "15m", hold_ms, end_ms)
        hold_stats = _mfe_mae(r["side"], r["entry"], kl_hold)
        # 出场后继续能走的 MFE（相对入场）
        post = _mfe_mae(r["side"], r["entry"], kl_ext) if kl_ext else {"mfe_pct": 0.0}
        post_partial = _path_after_first_partial(
            r["side"], r["entry"], r["first_partial_ts"], r["exit_ts"], kl_hold
        )
        # 相对持仓期峰值的「落袋率」
        mfe = hold_stats["mfe_pct"]
        realized = float(r["realized_price_pct"] or 0)
        capture = (realized / mfe * 100) if mfe > 0.2 else None
        # 出场后 4h 是否还有更大空间（过早）
        early = False
        leave_on_table = 0.0
        if post["mfe_pct"] > mfe + 1.0 and post["mfe_pct"] >= realized + 2.0:
            early = True
            leave_on_table = round(post["mfe_pct"] - realized, 2)
        # 分类
        bucket = "ok_capture"
        if mfe >= TP1_OLD and realized < TP1_NEW and not r["has_partial"]:
            bucket = "missed_lock_despite_win"  # 罕见：盈利但几乎没锁
        elif capture is not None and capture < 35 and mfe >= 4:
            bucket = "low_capture_high_mfe"
        elif early and leave_on_table >= 3:
            bucket = "early_exit_left_run"
        elif r["has_partial"] and post_partial["post_partial_mfe_pct"] >= realized + 3:
            bucket = "trimmed_then_ran"
        elif mfe < 3 and realized > 0:
            bucket = "small_scalp"

        row = {
            **{k: v for k, v in r.items() if k not in ("entry_ts", "exit_ts", "first_partial_ts")},
            "entry_ts": r["entry_ts"].isoformat() if r["entry_ts"] else None,
            "exit_ts": r["exit_ts"].isoformat() if r["exit_ts"] else None,
            "mfe_pct": mfe,
            "mae_pct": hold_stats["mae_pct"],
            "capture_pct_of_mfe": round(capture, 1) if capture is not None else None,
            "post_exit_4h_mfe_pct": post["mfe_pct"],
            "leave_on_table_pct": leave_on_table if early else 0.0,
            "early_exit": early,
            "post_partial_mfe_pct": post_partial["post_partial_mfe_pct"],
            "bucket": bucket,
            "kl_hold_bars": len(kl_hold),
            "kl_post_bars": len(kl_ext),
        }
        analyses.append(row)
        print(
            f"  {r['symbol']} {r['side']} net={r['net_pnl']:+.1f}U "
            f"hold={r['hold_h']}h score={r['score']} "
            f"realized_px={realized:+.2f}% mfe={mfe:+.2f}% "
            f"capture={row['capture_pct_of_mfe']}% "
            f"post4h_mfe={post['mfe_pct']:+.2f}% "
            f"types={','.join(r['close_types'][:4])} "
            f"bucket={bucket}"
        )

    # 汇总桶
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
            f"  early_exit(left>=~2-3% run in 4h)={early_n}/{len(analyses)} "
            f"avg post4h_mfe={sum(posts)/len(posts):+.2f}%"
        )
        # 对照新旧 TP1
        hit_old = sum(1 for a in analyses if a["mfe_pct"] >= TP1_OLD)
        hit_new = sum(1 for a in analyses if a["mfe_pct"] >= TP1_NEW)
        print(
            f"  MFE≥TP1_old({TP1_OLD:g}%)={hit_old}/{len(analyses)} "
            f"MFE≥TP1_new({TP1_NEW:g}%)={hit_new}/{len(analyses)}"
        )

    # 全量盈利结构（无 K 线）：净利分布 + 出场类型
    print("\n=== all wins net_pnl distribution")
    pnls = [r["net_pnl"] for r in roundtrips]
    if pnls:
        pnls_s = sorted(pnls)
        def pct(p):
            i = min(len(pnls_s) - 1, max(0, int(round((p / 100) * (len(pnls_s) - 1)))))
            return pnls_s[i]
        print(
            f"  n={len(pnls)} sum={sum(pnls):+.1f} avg={sum(pnls)/len(pnls):+.1f} "
            f"p50={pct(50):+.1f} p90={pct(90):+.1f} max={max(pnls):+.1f}"
        )

    print("\n=== TOP 12 wins (db only)")
    for r in roundtrips[:12]:
        print(
            f"  {r['symbol']} {r['side']} {r['net_pnl']:+.1f}U "
            f"px%={r['realized_price_pct']:+.2f} hold={r['hold_h']}h "
            f"score={r['score']} open={r['open_type']} "
            f"closes={r['close_types']} db_peak%={r['db_peak_pnl']}"
        )

    # 纯利润但无分批（异常）
    pure = [r for r in roundtrips if not r["has_partial"]]
    print(f"\n=== wins WITHOUT partial/spike: {len(pure)}/{len(roundtrips)}")
    for r in pure[:10]:
        print(
            f"  {r['symbol']} {r['net_pnl']:+.1f}U types={r['close_types']} "
            f"px%={r['realized_price_pct']:+.2f} hold={r['hold_h']}h"
        )

    print("\n=== done")


if __name__ == "__main__":
    main()
