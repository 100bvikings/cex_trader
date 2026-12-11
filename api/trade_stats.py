"""平仓统计：仓位级胜率 / 期望值（避免分批平仓抬高成交胜率）。"""

from __future__ import annotations

import sqlite3
from typing import Any


_CLOSE_SIDES = ("sell", "close_long", "close_short")
_EXCHANGE_MODES = ("binance_demo", "live", "live_futures", "venue")


def position_close_stats(
    conn: sqlite3.Connection,
    *,
    exchange: str | None = None,
    since: str | None = None,
    exchange_only: bool = True,
) -> dict[str, Any]:
    """按 position_id 汇总净盈亏后计算胜率与期望。

    返回:
      closed_positions / closed_wins / win_rate
      avg_win_usdt / avg_loss_usdt / expectancy_usdt
      closed_fills（原始平仓笔数，供对照）
      avg_fill_pnl_pct（成交级均盈%，易被切片抬高，仅对照）
    """
    modes = ", ".join(f"'{m}'" for m in _EXCHANGE_MODES)
    sides = ", ".join(f"'{s}'" for s in _CLOSE_SIDES)
    where = [
        f"side IN ({sides})",
        "pnl_usdt IS NOT NULL",
    ]
    args: list[Any] = []
    if exchange_only:
        where.append(f"mode IN ({modes})")
        where.append("exchange_order_id IS NOT NULL")
        where.append("TRIM(CAST(exchange_order_id AS TEXT)) != ''")
    else:
        where.append("mode = 'paper'")
    if exchange:
        where.append("LOWER(COALESCE(exchange, 'binance')) = ?")
        args.append(exchange.lower())
    if since:
        where.append("signal_time >= ?")
        args.append(since)

    sql = f"""
        SELECT
          COALESCE(position_id, id) AS pid,
          SUM(pnl_usdt) AS net_pnl,
          COUNT(*) AS fill_n,
          AVG(pnl_pct) AS avg_pct
        FROM trade_records
        WHERE {' AND '.join(where)}
        GROUP BY COALESCE(position_id, id)
    """
    rows = conn.execute(sql, args).fetchall()
    if not rows:
        return {
            "closed_positions": 0,
            "closed_wins": None,
            "win_rate": None,
            "avg_win_usdt": None,
            "avg_loss_usdt": None,
            "expectancy_usdt": None,
            "closed_fills": 0,
            "avg_fill_pnl_pct": None,
            "sum_pnl_usdt": 0.0,
        }

    nets = [float(r["net_pnl"] or 0) for r in rows]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    fill_n = sum(int(r["fill_n"] or 0) for r in rows)
    # 成交级均盈：对各仓均价再简单平均（近似）；更准确可另查
    fill_pct_row = conn.execute(
        f"""SELECT AVG(pnl_pct) AS avg_pnl FROM trade_records
            WHERE {' AND '.join(where)}""",
        args,
    ).fetchone()
    avg_fill_pct = fill_pct_row["avg_pnl"] if fill_pct_row else None

    n = len(nets)
    win_n = len(wins)
    avg_win = sum(wins) / win_n if wins else None
    avg_loss = sum(losses) / len(losses) if losses else None
    return {
        "closed_positions": n,
        "closed_wins": win_n,
        "win_rate": round(win_n / n * 100, 1) if n else None,
        "avg_win_usdt": round(avg_win, 2) if avg_win is not None else None,
        "avg_loss_usdt": round(avg_loss, 2) if avg_loss is not None else None,
        "expectancy_usdt": round(sum(nets) / n, 2) if n else None,
        "closed_fills": fill_n,
        "avg_fill_pnl_pct": round(float(avg_fill_pct), 2) if avg_fill_pct is not None else None,
        "sum_pnl_usdt": round(sum(nets), 2),
    }
