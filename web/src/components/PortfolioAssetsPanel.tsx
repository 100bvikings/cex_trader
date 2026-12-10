"use client";

import { useEffect, useMemo, useState } from "react";
import PortfolioCard, { Holding } from "@/components/PortfolioCard";
import { useVenue } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import { isCashSymbol } from "@/lib/format";
import { venueLabel } from "@/lib/venues";
import type { DashboardSummary } from "@/app/DashboardClient";

type PortfolioPayload = {
  total_usdt?: number;
  cash_usdt?: number;
  positions_value_usdt?: number;
  holdings?: Holding[];
  wallets?: { spot: number; usdt_m: number };
  futures_equity_usdt?: number;
  open_futures_positions?: number;
  open_positions?: number;
  venue?: string;
  connected?: boolean;
  error?: string | null;
};

type BootSummary = Pick<
  DashboardSummary,
  | "win_rate"
  | "closed_wins"
  | "avg_pnl_pct"
  | "total_pnl_pct"
  | "closed_trades"
  | "open_positions"
  | "open_futures_positions"
  | "max_open_positions"
  | "remaining_slots"
  | "trading_mode_label"
>;

/**
 * 总览「模拟盘总资产」：跟随顶部交易所切换。
 * - 选中某一所：只展示该所
 * - 选「全部」：用 Tab 切换各所详情（不再把合计权益叠在币安持仓上）
 */
export default function PortfolioAssetsPanel({
  tradingModeLabel,
}: {
  tradingModeLabel?: string;
}) {
  const { venue, venueQuery, isAll, venues } = useVenue();
  const enabledVenues = useMemo(
    () => (venues.length ? venues : [{ id: "binance", name: "Binance", name_zh: "币安", enabled: true, demo: true }]),
    [venues],
  );
  const [assetTab, setAssetTab] = useState<string>("binance");
  const [portfolio, setPortfolio] = useState<PortfolioPayload | null>(null);
  const [stats, setStats] = useState<BootSummary | null>(null);
  const [loading, setLoading] = useState(true);

  // 顶部切到具体所 → 锁死该所；切回全部 → 保留/校正 Tab
  useEffect(() => {
    if (!isAll) {
      setAssetTab(venue);
      return;
    }
    if (!enabledVenues.some((v) => v.id === assetTab)) {
      setAssetTab(enabledVenues[0]?.id || "binance");
    }
  }, [isAll, venue, enabledVenues, assetTab]);

  const portfolioVenue = isAll ? assetTab : venueQuery;

  useEffect(() => {
    let cancelled = false;
    const load = (showLoading = false) => {
      if (showLoading) setLoading(true);
      const vq = encodeURIComponent(portfolioVenue);
      const port = apiFetch<PortfolioPayload>(`/api/portfolio?venue=${vq}`);
      const boot = apiFetch<{ summary: BootSummary }>(
        `/api/dashboard/bootstrap?alerts_limit=1&trades_limit=1&venue=${vq}`,
      );
      Promise.all([port, boot])
        .then(([p, b]) => {
          if (cancelled) return;
          setPortfolio(p);
          setStats(b.summary || null);
        })
        .catch(() => {
          if (!cancelled) {
            setPortfolio(null);
            setStats(null);
          }
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    };
    load(true);
    const t = setInterval(() => load(false), 15_000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [portfolioVenue]);

  const activeVenueMeta = enabledVenues.find((v) => v.id === portfolioVenue);
  const venueName = venueLabel(activeVenueMeta) || portfolioVenue;
  const holdings = portfolio?.holdings || [];
  const openFromHoldings = holdings.filter((h) => !isCashSymbol(h.symbol)).length;

  const openPositions =
    portfolio?.open_positions ??
    stats?.open_positions ??
    (portfolioVenue === "binance" ? undefined : openFromHoldings);
  const openPositionsProp =
    openPositions == null ? undefined : openPositions;

  if (loading && !portfolio) {
    return (
      <div className="card flex h-full flex-col p-4 sm:col-span-2">
        <div className="text-xs uppercase tracking-wide text-bn-muted">总资产</div>
        <div className="mt-1 font-mono text-2xl font-semibold text-bn-yellow">—</div>
        <div className="mt-4 text-sm text-bn-muted">加载中…</div>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col gap-2 sm:col-span-2">
      {isAll && enabledVenues.length > 1 && (
        <div className="mobile-nav-scroll flex gap-2 overflow-x-auto pb-0.5">
          {enabledVenues.map((v) => (
            <button
              key={v.id}
              type="button"
              onClick={() => setAssetTab(v.id)}
              className={`shrink-0 rounded px-3 py-1.5 text-xs ${
                assetTab === v.id
                  ? "border border-bn-yellow/40 bg-bn-yellow/20 text-bn-yellow"
                  : "border border-bn-border text-bn-muted hover:text-bn-text"
              }`}
            >
              {venueLabel(v)}
            </button>
          ))}
        </div>
      )}
      <PortfolioCard
        total={portfolio?.total_usdt ?? 0}
        cashUsdt={portfolio?.cash_usdt ?? 0}
        positionsValueUsdt={portfolio?.positions_value_usdt ?? 0}
        holdings={holdings}
        wallets={portfolio?.wallets}
        futuresEquityUsdt={portfolio?.futures_equity_usdt}
        openFuturesPositions={
          portfolio?.open_futures_positions ??
          stats?.open_futures_positions ??
          undefined
        }
        winRate={stats?.win_rate}
        closedWins={stats?.closed_wins}
        avgPnlPct={stats?.avg_pnl_pct}
        totalPnlPct={stats?.total_pnl_pct}
        closedTrades={stats?.closed_trades}
        openPositions={openPositionsProp}
        maxOpenPositions={
          portfolioVenue === "binance" ? stats?.max_open_positions : undefined
        }
        remainingSlots={
          portfolioVenue === "binance"
            ? stats?.remaining_slots ?? undefined
            : undefined
        }
        tradingModeLabel={tradingModeLabel || stats?.trading_mode_label}
        venueLabel={venueName}
        connected={portfolio?.connected}
        error={portfolio?.error}
      />
    </div>
  );
}
