"use client";

export type MonthTarget = {
  id: string;
  label: string;
  pct: number;
};

export type MonthStats = {
  label: string;
  closed_trades: number;
  closed_wins?: number | null;
  win_rate?: number | null;
  avg_pnl_pct?: number | null;
  pnl_pct: number;
  start_equity: number;
  targets: MonthTarget[];
};

const MONTHLY_TRADES_ASSUMPTION = 12;
const AVG_WIN_ACCOUNT_PCT = 3.6;
const AVG_LOSS_ACCOUNT_PCT = 1.8;

function requiredWinRateForTarget(targetPct: number, tradesPerMonth = MONTHLY_TRADES_ASSUMPTION) {
  const eNeeded = targetPct / tradesPerMonth;
  const w = (eNeeded + AVG_LOSS_ACCOUNT_PCT) / (AVG_WIN_ACCOUNT_PCT + AVG_LOSS_ACCOUNT_PCT);
  return Math.min(100, Math.max(0, w * 100));
}

function progressPct(current: number, target: number) {
  if (target <= 0) return 0;
  return Math.min(100, Math.max(0, (current / target) * 100));
}

function pnlColor(v: number) {
  if (v > 0) return "text-bn-green";
  if (v < 0) return "text-bn-red";
  return "text-bn-muted";
}

export default function MonthProgressCard({ month }: { month: MonthStats }) {
  const losses = month.closed_trades - (month.closed_wins ?? 0);
  const reasonableTarget = month.targets.find((t) => t.id === "reasonable")?.pct ?? 12;

  return (
    <div className="card p-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <div className="text-xs uppercase tracking-wide text-bn-muted">本月进度</div>
          <div className="mt-1 text-sm text-bn-muted">{month.label}</div>
        </div>
        <div className={`font-mono text-lg font-semibold ${pnlColor(month.pnl_pct)}`}>
          月盈亏 {month.pnl_pct >= 0 ? "+" : ""}
          {month.pnl_pct.toFixed(1)}%
        </div>
      </div>

      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-bn-muted">
        <span>
          平仓{" "}
          <span className="font-mono font-medium text-bn-text">{month.closed_trades}</span> 笔
        </span>
        <span>
          胜率{" "}
          <span className="font-mono font-medium text-bn-text">
            {month.win_rate != null ? `${month.win_rate.toFixed(1)}%` : "—"}
          </span>
          {month.closed_trades > 0 && month.closed_wins != null && (
            <span className="ml-1">
              （{month.closed_wins}胜{losses}负）
            </span>
          )}
        </span>
        {month.avg_pnl_pct != null && (
          <span>
            均盈{" "}
            <span className={`font-mono font-medium ${pnlColor(month.avg_pnl_pct)}`}>
              {month.avg_pnl_pct >= 0 ? "+" : ""}
              {month.avg_pnl_pct.toFixed(1)}%
            </span>
          </span>
        )}
        <span>
          月初基准 <span className="font-mono font-medium text-bn-text">{month.start_equity.toFixed(0)} U</span>
        </span>
      </div>

      <div className="mt-4 space-y-3">
        {month.targets.map((target) => {
          const pct = progressPct(month.pnl_pct, target.pct);
          const reached = month.pnl_pct >= target.pct;
          const barColor =
            target.id === "aggressive"
              ? "bg-bn-yellow"
              : target.id === "reasonable"
                ? "bg-bn-green"
                : "bg-bn-muted";
          return (
            <div key={target.id}>
              <div className="mb-1 flex items-center justify-between text-xs">
                <span className="text-bn-muted">
                  {target.label} <span className="font-mono text-bn-text">+{target.pct}%</span>
                </span>
                <span className={`font-mono ${reached ? "text-bn-green" : "text-bn-muted"}`}>
                  {pct.toFixed(0)}%
                </span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-bn-bg">
                <div
                  className={`h-full rounded-full transition-all ${barColor}`}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>

      <p className="mt-4 text-xs leading-relaxed text-bn-muted">
        参考：胜率按完整仓位净盈亏计（非分批笔数）。按均仓约 12%、月{" "}
        {MONTHLY_TRADES_ASSUMPTION} 仓估算，达到合理档（+{reasonableTarget}%）约需仓位胜率{" "}
        <span className="font-mono text-bn-yellow">
          {requiredWinRateForTarget(reasonableTarget).toFixed(0)}%+
        </span>
        。进度条按本月账户盈亏相对各档目标计算。
      </p>
    </div>
  );
}
