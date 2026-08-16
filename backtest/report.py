"""回测报告。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class BacktestReport:
    run_id: str
    symbol: str
    market: str
    start: datetime
    end: datetime
    initial_balance: float
    final_balance: float
    alerts: list[dict[str, Any]] = field(default_factory=list)
    trades: list[dict[str, Any]] = field(default_factory=list)
    win_count: int = 0
    loss_count: int = 0

    @property
    def total_return_pct(self) -> float:
        if self.initial_balance <= 0:
            return 0.0
        return (self.final_balance - self.initial_balance) / self.initial_balance * 100

    @property
    def win_rate(self) -> float:
        total = self.win_count + self.loss_count
        return self.win_count / total * 100 if total else 0.0

    def format_text(self) -> str:
        lines = [
            f"=== Backtest: {self.symbol} {self.market.upper()} ===",
            f"Period: {self.start.date()} ~ {self.end.date()}",
            f"Initial: {self.initial_balance:,.2f} USDT → Final: {self.final_balance:,.2f} USDT",
            f"Return: {self.total_return_pct:+.2f}% | Trades: {len(self.trades)} | Win rate: {self.win_rate:.1f}%",
            f"Alerts: {len(self.alerts)}",
            "",
            "--- Alerts ---",
        ]
        for a in self.alerts:
            lines.append(
                f"{a['time']} [{a['level']}] {a['type']} @ ${a['price']:.6g} score={a.get('score', 0)}"
            )
        lines.append("")
        lines.append("--- Trades ---")
        for t in self.trades:
            pnl = t.get("pnl_pct")
            pnl_str = f" PnL {pnl:+.1f}%" if pnl is not None else ""
            lines.append(
                f"{t['time']} {t['side'].upper()} @ ${t['price']:.6g} "
                f"${t['cost_usdt']:.0f}{pnl_str} balance={t.get('balance_after', 0):,.2f}"
            )
        return "\n".join(lines)

    def save(self, report_dir: str | Path) -> Path:
        out_dir = Path(report_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{self.run_id}_{self.symbol}.txt"
        path.write_text(self.format_text(), encoding="utf-8")
        return path
