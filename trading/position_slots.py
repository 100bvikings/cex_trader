"""开仓槽位：满仓时用更好信号替换盈利最低的持仓。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

from trading.futures_fees import unrealized_pnl_futures

logger = logging.getLogger(__name__)

MarketKind = Literal["spot", "usdt_m"]


@dataclass(frozen=True)
class ReplacePolicy:
    enabled: bool = True
    min_new_score: float = 58.0
    score_edge: float = 0.0  # new_score >= victim_entry_score + edge
    # 被替仓浮亏已深于该阈值（%）则禁止替换，避免「亏更多换仓」
    # 例如 -1.5 表示 pnl_pct < -1.5 时不腾槽；None 关闭此限制
    max_victim_loss_pct: float | None = None


def load_replace_policy(config: dict[str, Any] | None) -> ReplacePolicy:
    cfg = (config or {}).get("trading", {}).get("replace_when_full") or {}
    max_loss: float | None = None
    if "max_victim_loss_pct" in cfg and cfg.get("max_victim_loss_pct") is not None:
        try:
            max_loss = float(cfg.get("max_victim_loss_pct"))
        except (TypeError, ValueError):
            max_loss = None
    return ReplacePolicy(
        enabled=bool(cfg.get("enabled", True)),
        min_new_score=float(cfg.get("min_new_score", 58)),
        score_edge=float(cfg.get("score_edge", 0)),
        max_victim_loss_pct=max_loss,
    )


def spot_unrealized_pnl_pct(pos: dict[str, Any], mark_price: float) -> float:
    entry = float(pos.get("entry_price") or 0)
    if entry <= 0 or mark_price <= 0:
        return 0.0
    return (float(mark_price) / entry - 1.0) * 100.0


def futures_unrealized_pnl_pct(pos: dict[str, Any], mark_price: float) -> float:
    side = str(pos.get("position_side") or "LONG").upper()
    if side not in ("LONG", "SHORT"):
        side = "LONG"
    _, pct = unrealized_pnl_futures(
        side=side,  # type: ignore[arg-type]
        entry_price=float(pos.get("entry_price") or 0),
        mark_price=float(mark_price),
        quantity=float(pos.get("quantity") or 0),
    )
    return float(pct)


def select_lowest_profit_position(
    positions: list[dict[str, Any]],
    *,
    mark_prices: dict[str, float],
    market: MarketKind = "spot",
) -> tuple[dict[str, Any], float] | None:
    """按未实现盈亏%选择盈利最低（最差）的持仓。"""
    if not positions:
        return None
    ranked: list[tuple[dict[str, Any], float]] = []
    for pos in positions:
        sym = str(pos.get("symbol") or "")
        mark = float(mark_prices.get(sym) or pos.get("entry_price") or 0)
        if market == "usdt_m":
            pnl = futures_unrealized_pnl_pct(pos, mark)
        else:
            pnl = spot_unrealized_pnl_pct(pos, mark)
        ranked.append((pos, pnl))
    ranked.sort(key=lambda x: x[1])  # 最低盈利优先
    return ranked[0]


def entry_score_for_position(db: Any, conn: Any, position_id: int) -> float:
    """从开仓成交记录读取入场分数；无则 0。"""
    if db is None or conn is None or not position_id:
        return 0.0
    try:
        row = conn.execute(
            """SELECT score FROM trades
               WHERE position_id = ?
                 AND side IN ('buy', 'open_long', 'open_short')
               ORDER BY id ASC LIMIT 1""",
            (int(position_id),),
        ).fetchone()
    except Exception:
        return 0.0
    if not row:
        return 0.0
    try:
        return float(row["score"] if hasattr(row, "keys") else row[0] or 0)
    except (TypeError, ValueError, KeyError, IndexError):
        return 0.0


def should_replace_with_signal(
    *,
    new_score: float,
    victim_entry_score: float,
    policy: ReplacePolicy,
) -> bool:
    if not policy.enabled:
        return False
    if float(new_score) < policy.min_new_score:
        return False
    return float(new_score) >= float(victim_entry_score) + policy.score_edge


def try_free_slot_for_better_signal(
    *,
    positions: list[dict[str, Any]],
    max_open: int,
    new_score: float,
    mark_prices: dict[str, float],
    market: MarketKind,
    policy: ReplacePolicy,
    db: Any = None,
    conn: Any = None,
) -> dict[str, Any] | None:
    """满仓且新信号更好时，返回应平掉的盈利最低仓；否则 None。"""
    if max_open <= 0 or len(positions) < max_open:
        return None
    if not policy.enabled:
        return None
    picked = select_lowest_profit_position(
        positions, mark_prices=mark_prices, market=market
    )
    if not picked:
        return None
    victim, pnl_pct = picked
    max_loss = policy.max_victim_loss_pct
    if max_loss is not None and float(max_loss) < 0 and float(pnl_pct) < float(max_loss):
        logger.info(
            "Skip replace %s: victim already deep loss pnl=%+.1f%% < max_victim_loss=%g%%",
            victim.get("symbol"),
            pnl_pct,
            max_loss,
        )
        return None
    victim_score = entry_score_for_position(db, conn, int(victim.get("id") or 0))
    if not should_replace_with_signal(
        new_score=new_score,
        victim_entry_score=victim_score,
        policy=policy,
    ):
        logger.info(
            "Skip replace %s: new_score=%.1f victim_score=%.1f pnl=%+.1f%%",
            victim.get("symbol"),
            new_score,
            victim_score,
            pnl_pct,
        )
        return None
    logger.info(
        "Replace slot %s market=%s pnl=%+.1f%% victim_score=%.1f <- new_score=%.1f",
        victim.get("symbol"),
        market,
        pnl_pct,
        victim_score,
        new_score,
    )
    return victim
