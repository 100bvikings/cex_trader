#!/usr/bin/env python3
"""评估斩仓后走势：是躲过更大亏，还是砍飞了反弹。

对「亏损平仓」样本，用斩仓后 5m K 线相对入场价算：
- MFE：事后最大有利浮盈%
- MAE：事后最大不利浮亏%
- 持有到 1h/3h/6h/现在 的浮盈%

裁决：
- CORRECT_CUT：斩仓后无明显反弹到 +1%，且 MAE 比斩仓时更深 ≥1pp
- WRONG_CUT：斩仓后 MFE≥+1% 且反弹幅度超过斩仓亏损（本可回本/盈利）
- MIXED：既更深又反弹
- NEUTRAL：横盘
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SH = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc
FAPI = "https://www.binance.com/fapi/v1"

# open_at(SH), symbol, side, entry, exit, hold_h, cut_pnl%, reason
LOSS_CUTS = [
    ("2026-12-13T03:47:10+08:00", "BLURUSDT", "LONG", 0.00350995, 0.00346, 0.12, -7.513, "REPLACE_SLOT"),
    ("2026-12-13T10:10:38+08:00", "TRIAUSDT", "LONG", 0.00247, 0.00244, 3.17, -6.57, "CORE_TREND"),
    ("2026-12-13T03:21:55+08:00", "IOTXUSDT", "LONG", 0.00341, 0.003368, 1.28, -6.556, "REPLACE_SLOT"),
    ("2026-12-13T10:25:55+08:00", "牛来USDT", "LONG", 0.03491, 0.0345, 1.9, -6.12, "REPLACE_SLOT"),
    ("2026-12-13T10:14:41+08:00", "JELLYJELLYUSDT", "LONG", 0.05424, 0.05365, 0.34, -5.936, "MA_INVALIDATION"),
    ("2026-12-13T07:15:18+08:00", "WALUSDT", "SHORT", 0.0188, 0.0190, 0.76, -5.81, "STALE_ENTRY"),
    ("2026-12-13T03:54:27+08:00", "SAFEUSDT", "SHORT", 0.0584, 0.0590, 0.76, -5.64, "STALE_ENTRY"),
    ("2026-12-13T15:32:16+08:00", "BULLAUSDT", "LONG", 0.00645, 0.00632, 0.34, -10.572, "MA_INVALIDATION"),
    ("2026-12-12T23:17:13+08:00", "BEATUSDT", "LONG", 0.04416, 0.04378, 0.75, -4.8, "STALE_ENTRY"),
    ("2026-12-13T16:39:32+08:00", "LSKUSDT", "LONG", 0.1174, 0.1153065, 0.75, -9.412, "STALE_ENTRY"),
    ("2026-12-13T14:14:15+08:00", "BARDUSDT", "LONG", 0.0859, 0.0852, 0.01, -4.572, "BREAKEVEN"),
    ("2026-12-13T05:19:32+08:00", "TOSHIUSDT", "LONG", 6.74e-05, 6.69e-05, 0.41, -4.207, "CORE_TREND"),
    ("2026-12-13T07:15:16+08:00", "ONEUSDT", "SHORT", 0.00086, 0.000866, 0.76, -3.89, "STALE_ENTRY"),
    ("2026-12-13T06:28:45+08:00", "1000RATSUSDT", "LONG", 0.01108, 0.01101, 0.76, -3.657, "STALE_ENTRY"),
    ("2026-12-13T07:11:59+08:00", "SUIUSDT", "SHORT", 0.5769, 0.5805476, 1.15, -3.563, "CORE_TREND"),
    ("2026-12-13T02:25:12+08:00", "FORMUSDT", "LONG", 0.1372, 0.1364, 0.6, -3.414, "CORE_TREND"),
    ("2026-12-13T08:11:49+08:00", "FIGHTUSDT", "LONG", 0.031556, 0.031386, 0.36, -3.192, "CORE_TREND"),
    ("2026-12-13T01:36:23+08:00", "MUBARAKUSDT", "LONG", 0.02683, 0.02669, 5.58, -3.108, "CORE_TREND"),
    ("2026-12-13T16:31:20+08:00", "MONUSDT", "SHORT", 0.00677, 0.00683, 0.34, -4.934, "MA_INVALIDATION"),
    ("2026-12-13T08:26:19+08:00", "YBUSDT", "LONG", 0.0649, 0.0647, 5.36, -2.04, "CORE_TREND"),
    ("2026-12-13T12:45:20+08:00", "AVNTUSDT", "LONG", 0.052498, 0.0524, 0.66, -1.432, "REPLACE_SLOT"),
    ("2026-12-13T01:04:40+08:00", "LQTYUSDT", "LONG", 0.1218, 0.1214, 0.17, -2.041, "BREAKEVEN"),
    ("2026-12-13T12:20:04+08:00", "USELESSUSDT", "SHORT", 0.078, 0.078, 0.42, -0.5, "CORE_TREND"),
    ("2026-12-13T12:06:59+08:00", "我踏马来了USDT", "LONG", 0.006441, 0.006433, 0.29, -1.121, "BREAKEVEN"),
    ("2026-12-13T14:15:38+08:00", "RIVERUSDT", "LONG", 1.128, 1.127, 0.43, -0.943, "BREAKEVEN"),
]


def _get(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 cex-cut-eval"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode())


_SYMBOL_CACHE: dict[str, str] | None = None


def resolve_symbol(sym: str) -> str | None:
    global _SYMBOL_CACHE
    if all(ord(c) < 128 for c in sym):
        return sym
    if _SYMBOL_CACHE is None:
        info = _get(f"{FAPI}/exchangeInfo")
        assert isinstance(info, dict)
        _SYMBOL_CACHE = {}
        for s in info.get("symbols") or []:
            if s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING":
                _SYMBOL_CACHE[str(s.get("baseAsset") or "")] = str(s["symbol"])
                _SYMBOL_CACHE[str(s["symbol"])] = str(s["symbol"])
    base = sym.replace("USDT", "")
    if base in _SYMBOL_CACHE:
        return _SYMBOL_CACHE[base]
    for b, full in _SYMBOL_CACHE.items():
        if base and base in b:
            return full
    return None


def fetch_klines(symbol: str, start_ms: int, end_ms: int, interval: str = "5m") -> list:
    qs = urllib.parse.urlencode(
        {
            "symbol": symbol,
            "interval": interval,
            "startTime": start_ms,
            "endTime": end_ms,
            "limit": 1500,
        }
    )
    data = _get(f"{FAPI}/klines?{qs}")
    return data if isinstance(data, list) else []


def pnl_pct(side: str, entry: float, px: float) -> float:
    if entry <= 0 or px <= 0:
        return 0.0
    if side == "SHORT":
        return (entry - px) / entry * 100.0
    return (px - entry) / entry * 100.0


@dataclass
class Row:
    symbol: str
    side: str
    reason: str
    cut_pnl_pct: float
    mfe_pct: float
    mae_pct: float
    pnl_at_1h: float | None
    pnl_at_3h: float | None
    pnl_at_6h: float | None
    pnl_now: float | None
    recovered_to_be: bool
    verdict: str


def analyze(row: tuple) -> Row | None:
    open_s, sym, side, entry, exit_px, hold_h, cut_pnl, reason = row
    open_dt = datetime.fromisoformat(open_s).astimezone(UTC)
    close_dt = open_dt + timedelta(hours=float(hold_h))
    resolved = resolve_symbol(sym)
    if not resolved:
        print(f"SKIP unresolved {sym!r}")
        return None
    now = datetime.now(UTC)
    end_dt = min(now, close_dt + timedelta(hours=12))
    if end_dt <= close_dt:
        end_dt = now
    kl = fetch_klines(resolved, int(close_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000), "5m")
    if len(kl) < 2:
        kl = fetch_klines(
            resolved, int(close_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000), "15m"
        )
    if not kl:
        print(f"SKIP no klines {resolved} after {close_dt.astimezone(SH).isoformat()}")
        return None

    highs = [float(k[2]) for k in kl]
    lows = [float(k[3]) for k in kl]
    closes = [float(k[4]) for k in kl]
    times = [int(k[0]) for k in kl]

    if side == "LONG":
        best, worst = max(highs), min(lows)
    else:
        best, worst = min(lows), max(highs)

    mfe = pnl_pct(side, entry, best)
    mae = pnl_pct(side, entry, worst)

    def at_horizon(hours: float) -> float | None:
        target = close_dt + timedelta(hours=hours)
        if target > now + timedelta(minutes=1):
            return None
        px = None
        for t, c in zip(times, closes):
            if t <= int(target.timestamp() * 1000):
                px = c
        return pnl_pct(side, entry, px) if px is not None else None

    p1, p3, p6 = at_horizon(1), at_horizon(3), at_horizon(6)
    pnow = pnl_pct(side, entry, closes[-1])

    recovered = mfe >= 1.0
    to_be = mfe >= 0.2  # near/above breakeven
    got_worse = mae <= cut_pnl - 1.0

    if recovered and mfe >= abs(cut_pnl) * 0.5 and mfe > 0:
        if got_worse:
            verdict = "MIXED"
        else:
            verdict = "WRONG_CUT"
    elif got_worse and not recovered:
        verdict = "CORRECT_CUT"
    elif got_worse and recovered:
        verdict = "MIXED"
    else:
        verdict = "NEUTRAL"

    return Row(
        resolved,
        side,
        reason,
        cut_pnl,
        mfe,
        mae,
        p1,
        p3,
        p6,
        pnow,
        to_be,
        verdict,
    )


def main() -> None:
    rows: list[Row] = []
    for item in LOSS_CUTS:
        r = analyze(item)
        if r:
            rows.append(r)
        time.sleep(0.08)

    print("=== POST-CUT EVAL (price % vs entry, no leverage) ===")
    print(
        f"{'symbol':16} {'side':5} {'reason':14} {'cut%':7} {'MFE%':7} {'MAE%':7} "
        f"{'1h':7} {'3h':7} {'now%':7} verdict"
    )
    for r in rows:
        def f(x: float | None) -> str:
            return f"{x:+.2f}" if x is not None else "  n/a"

        print(
            f"{r.symbol:16} {r.side:5} {r.reason:14} {r.cut_pnl_pct:+6.2f} "
            f"{r.mfe_pct:+6.2f} {r.mae_pct:+6.2f} {f(r.pnl_at_1h):>7} {f(r.pnl_at_3h):>7} "
            f"{f(r.pnl_now):>7} {r.verdict}"
        )

    print("\n=== VERDICT COUNTS ===", dict(Counter(r.verdict for r in rows)))
    print(f"recovered near BE (MFE>=0.2%): {sum(1 for r in rows if r.recovered_to_be)}/{len(rows)}")

    print("\n=== BY CLOSE REASON ===")
    by: dict[str, list[Row]] = {}
    for r in rows:
        by.setdefault(r.reason, []).append(r)
    for reason, rs in sorted(by.items()):
        cc = Counter(x.verdict for x in rs)
        avg_mfe = sum(x.mfe_pct for x in rs) / len(rs)
        avg_mae = sum(x.mae_pct for x in rs) / len(rs)
        avg_now = sum(x.pnl_now or 0 for x in rs) / len(rs)
        print(
            f"  {reason}: n={len(rs)} {dict(cc)} "
            f"avgMFE={avg_mfe:+.2f}% avgMAE={avg_mae:+.2f}% avgNow={avg_now:+.2f}%"
        )

    held = [r for r in rows if r.pnl_now is not None]
    if held:
        cut_sum = sum(r.cut_pnl_pct for r in held)
        now_sum = sum(r.pnl_now or 0 for r in held)
        # Approx USDT: cut pnl was on ~1000 notional early / 500 later; use equal-weight %
        print(f"\n=== EQUAL-WEIGHT % SUM (n={len(held)}) ===")
        print(f"  at cut: {cut_sum:+.1f} pp")
        print(f"  if held to now: {now_sum:+.1f} pp")
        print(f"  hold - cut: {now_sum - cut_sum:+.1f} pp  (>0 means holding would look better)")

    print("\nCORRECT:", ", ".join(r.symbol for r in rows if r.verdict == "CORRECT_CUT") or "-")
    print("WRONG:", ", ".join(r.symbol for r in rows if r.verdict == "WRONG_CUT") or "-")
    print("MIXED:", ", ".join(r.symbol for r in rows if r.verdict == "MIXED") or "-")


if __name__ == "__main__":
    main()
