"""回测与 Dashboard 共用的完整仓位统计。"""

from typing import Any


def summarize_trips(trips: list[dict[str, Any]], *, initial: float) -> dict[str, Any]:
    n = len(trips)
    wins = [t["net_pnl_usdt"] for t in trips if t["net_pnl_usdt"] > 0]
    losses = [t["net_pnl_usdt"] for t in trips if t["net_pnl_usdt"] <= 0]
    net = sum(t["net_pnl_usdt"] for t in trips)
    gross_win = sum(wins)
    gross_loss = sum(losses)
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / n * 100, 2) if n else 0.0,
        "net_pnl_usdt": round(net, 2),
        "return_pct": round(net / initial * 100, 2) if initial else 0.0,
        "profit_factor": round(gross_win / abs(gross_loss), 3) if gross_loss else None,
        "avg_win_usdt": round(gross_win / len(wins), 2) if wins else 0.0,
        "avg_loss_usdt": round(gross_loss / len(losses), 2) if losses else 0.0,
        "fees_usdt": round(sum(t["fees_usdt"] for t in trips), 2),
        "funding_usdt": round(sum(t.get("funding_usdt", 0.0) for t in trips), 2),
        "avg_hold_hours": round(sum(t["hold_hours"] for t in trips) / n, 2) if n else 0.0,
    }
