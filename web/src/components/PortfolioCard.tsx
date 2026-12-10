"use client";

import Link from "next/link";
import { fmtPct, fmtUsd, displaySymbol, isCashSymbol } from "@/lib/format";

export type Holding = {
  symbol: string;
  quantity: number;
  price: number;
  value_usdt: number;
  entry_cost_usdt?: number;
  pnl_usdt?: number;
  pnl_pct?: number;
  weight_pct: number;
};

export default function PortfolioCard({
  total,
  cashUsdt,
  positionsValueUsdt,
  holdings,
  wallets,
  futuresEquityUsdt,
  openFuturesPositions,
  winRate,
  closedWins,
  avgPnlPct,
  totalPnlPct,
  closedTrades,
  openPositions,
  maxOpenPositions,
  remainingSlots,
  tradingModeLabel,
  venueLabel,
  connected,
  error,
}: {
  total: number;
  cashUsdt: number;
  positionsValueUsdt: number;
  holdings: Holding[];
  wallets?: { spot: number; usdt_m: number };
  futuresEquityUsdt?: number;
  openFuturesPositions?: number;
  winRate?: number | null;
  closedWins?: number | null;
  avgPnlPct?: number | null;
  totalPnlPct?: number | null;
  closedTrades?: number;
  openPositions?: number | null;
  maxOpenPositions?: number;
  remainingSlots?: number | null;
  tradingModeLabel?: string;
  venueLabel?: string;
  connected?: boolean;
  error?: string | null;
}) {
  const hasClosed = (closedTrades ?? 0) > 0;
  const wins = closedWins ?? 0;
  const losses = hasClosed ? (closedTrades ?? 0) - wins : 0;
  const totalPnlColor =
    totalPnlPct == null
      ? "text-bn-muted"
      : totalPnlPct >= 0
        ? "text-bn-green"
        : "text-bn-red";
  const winColor =
    !hasClosed || winRate === undefined || winRate === null
      ? "text-bn-muted"
      : winRate >= 50
        ? "text-bn-green"
        : "text-bn-text";
  const titleBase = tradingModeLabel ? `${tradingModeLabel}总资产` : "总资产";

  return (
    <div className="card flex h-full min-h-0 flex-1 flex-col p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs uppercase tracking-wide text-bn-muted">
          {titleBase}
          {venueLabel ? (
            <span className="ml-1.5 normal-case tracking-normal text-bn-yellow">
              · {venueLabel}
            </span>
          ) : null}
        </div>
        {connected === false && (
          <span className="rounded bg-bn-red/15 px-1.5 py-0.5 text-[10px] text-bn-red">
            离线{error ? ` · ${error}` : ""}
          </span>
        )}
      </div>
      <div className="mt-1 font-mono text-2xl font-semibold text-bn-yellow">{fmtUsd(total)}</div>
      <div className={`mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-1 font-mono text-base font-semibold sm:text-lg ${winColor}`}>
        {hasClosed && winRate != null ? (
          <>
            <span>胜率 {winRate.toFixed(1)}%</span>
            {hasClosed && (
              <span className="text-sm font-normal text-bn-muted">
                （{wins}胜{losses}负）
              </span>
            )}
            {avgPnlPct != null && (
              <span className="text-sm font-normal text-bn-muted">
                · 均盈 {avgPnlPct >= 0 ? "+" : ""}
                {avgPnlPct.toFixed(1)}%
              </span>
            )}
            {totalPnlPct != null && (
              <span className={`text-sm font-normal ${totalPnlColor}`}>
                · 总盈亏 {totalPnlPct >= 0 ? "+" : ""}
                {totalPnlPct.toFixed(1)}%
              </span>
            )}
          </>
        ) : (
          <>
            <span>胜率 —</span>
            <span className="text-sm font-normal text-bn-muted">（暂无平仓交易）</span>
            {totalPnlPct != null && (
              <span className={`text-sm font-normal ${totalPnlColor}`}>
                · 总盈亏 {totalPnlPct >= 0 ? "+" : ""}
                {totalPnlPct.toFixed(1)}%
              </span>
            )}
          </>
        )}
      </div>
      <div className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-xs text-bn-muted">
        <span>
          现货 {fmtUsd((wallets?.spot ?? cashUsdt) + positionsValueUsdt)}
          <span className="text-bn-muted/80">
            {" "}
            （现金 {fmtUsd(wallets?.spot ?? cashUsdt)} · 持仓 {fmtUsd(positionsValueUsdt)}）
          </span>
        </span>
        {wallets && (
          <>
            <span>
              · 合约 {fmtUsd(futuresEquityUsdt ?? wallets.usdt_m)}
              {futuresEquityUsdt !== undefined && futuresEquityUsdt !== wallets.usdt_m && (
                <span className="text-bn-muted/80"> （可用 {fmtUsd(wallets.usdt_m)}）</span>
              )}
            </span>
          </>
        )}
      </div>
      {(openPositions != null || maxOpenPositions !== undefined) && (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-bn-muted">
          <span>
            现货持仓{" "}
            <span className="font-mono font-medium text-bn-text">{openPositions ?? "—"}</span>
            {openFuturesPositions !== undefined && (
              <>
                {" "}
                · 合约{" "}
                <span className="font-mono font-medium text-bn-text">{openFuturesPositions}</span>
              </>
            )}
          </span>
          {maxOpenPositions !== undefined && (
            <span>
              最大{" "}
              <span className="font-mono font-medium text-bn-yellow">{maxOpenPositions}</span> 种
            </span>
          )}
          {remainingSlots != null && (
            <span>
              还可买{" "}
              <span
                className={`font-mono font-medium ${
                  remainingSlots > 0 ? "text-bn-green" : "text-bn-muted"
                }`}
              >
                {remainingSlots}
              </span>{" "}
              种
            </span>
          )}
        </div>
      )}
      <div className="mt-4 space-y-2">
        {holdings.map((h) => {
          const cash = isCashSymbol(h.symbol);
          return (
          <div key={h.symbol}>
            <div className="mb-1 flex items-center justify-between text-sm">
              {cash ? (
                <span className="font-mono font-medium">{displaySymbol(h.symbol)}</span>
              ) : (
                <Link
                  href={`/symbol/${h.symbol}`}
                  className="font-mono font-medium text-bn-text transition hover:text-bn-yellow"
                >
                  {displaySymbol(h.symbol)}
                </Link>
              )}
              <span className="font-mono">{fmtUsd(h.value_usdt)}</span>
            </div>
            <div className="flex items-center gap-2">
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-bn-bg">
                <div
                  className={`h-full rounded-full ${cash ? "bg-bn-muted" : "bg-bn-yellow"}`}
                  style={{ width: `${Math.min(100, Math.max(0, h.weight_pct))}%` }}
                />
              </div>
              <span className="w-12 text-right text-xs text-bn-muted">
                {Number.isFinite(h.weight_pct) ? `${h.weight_pct.toFixed(1)}%` : "—"}
              </span>
            </div>
            {!cash && (
              <div className="mt-0.5 flex justify-between text-xs text-bn-muted">
                <span>
                  {h.quantity.toPrecision(4)} @ {h.price > 0 ? h.price.toPrecision(6) : "—"}
                </span>
                {h.pnl_pct !== undefined && (
                  <span className={h.pnl_pct >= 0 ? "text-bn-green" : "text-bn-red"}>
                    {fmtPct(h.pnl_pct)}
                  </span>
                )}
              </div>
            )}
          </div>
          );
        })}
        {!holdings.length && (
          <div className="py-4 text-center text-sm text-bn-muted">暂无资产数据</div>
        )}
      </div>
    </div>
  );
}
