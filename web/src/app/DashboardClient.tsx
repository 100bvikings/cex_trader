"use client";

import { useEffect, useState } from "react";
import PortfolioCard, { Holding } from "@/components/PortfolioCard";
import MonthProgressCard, { MonthStats } from "@/components/MonthProgressCard";
import MonitorRadar from "@/components/MonitorRadar";
import { useAlertWs } from "@/hooks/useAlertWs";
import { AlertItem } from "@/components/AlertCard";
import {
  AlertPreviewCard,
  TradePreview,
  TradePreviewCard,
} from "@/components/DashboardPreviewCards";
import VenuesOverview from "@/components/VenuesOverview";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";

export type DashboardSummary = {
  balance: number;
  cash_usdt: number;
  positions_value_usdt: number;
  holdings: Holding[];
  wallets?: { spot: number; usdt_m: number };
  spot_equity_usdt?: number;
  futures_equity_usdt?: number;
  open_positions: number;
  open_futures_positions?: number;
  max_open_positions: number;
  remaining_slots: number;
  alerts_today: number;
  win_rate: number | null;
  closed_wins?: number | null;
  avg_pnl_pct: number | null;
  total_pnl_pct?: number;
  closed_trades: number;
  month?: MonthStats;
  trading_mode?: string;
  trading_mode_label?: string;
  monitor: {
    tickers_processed?: number;
    alerts?: number;
    status?: string;
    trading_mode?: string;
    trading_mode_label?: string;
  };
};

export type DashboardBootstrap = {
  summary: DashboardSummary;
  alerts: { items: AlertItem[]; total: number };
  trades: { items: TradePreview[]; total: number };
};

export default function DashboardClient({
  initialBootstrap,
}: {
  initialBootstrap: DashboardBootstrap | null;
}) {
  const { connected } = useAlertWs();
  const { venueQuery, isAll } = useVenue();
  const venueTitle = useVenueTitle();
  const [summary, setSummary] = useState<DashboardSummary | null>(initialBootstrap?.summary ?? null);
  const [alerts, setAlerts] = useState<AlertItem[]>(initialBootstrap?.alerts.items ?? []);
  const [trades, setTrades] = useState<TradePreview[]>(initialBootstrap?.trades.items ?? []);

  const [loading, setLoading] = useState(!initialBootstrap);

  useEffect(() => {
    let cancelled = false;
    const refresh = (showLoading = false) => {
      if (showLoading) setLoading(true);
      // 总览：资产按所选所；告警/成交按 venue 过滤（策略仍共享）
      const boot = apiFetch<DashboardBootstrap>(
        `/api/dashboard/bootstrap?alerts_limit=20&trades_limit=20&venue=${encodeURIComponent(venueQuery)}`,
      );
      const port = apiFetch<{
        total_usdt?: number;
        cash_usdt?: number;
        positions_value_usdt?: number;
        holdings?: Holding[];
        wallets?: { spot: number; usdt_m: number };
        futures_equity_usdt?: number;
        open_futures_positions?: number;
        venues_aggregate?: { equity_usdt: number };
      }>(`/api/portfolio?venue=${encodeURIComponent(venueQuery)}`);
      const al = apiFetch<{ items: AlertItem[] }>(
        `/api/alerts?limit=20&offset=0&venue=${encodeURIComponent(venueQuery)}`,
      );
      const tr = apiFetch<{ items: TradePreview[] }>(
        `/api/trades?limit=20&offset=0&venue=${encodeURIComponent(venueQuery)}`,
      );
      Promise.all([boot, port, al, tr])
        .then(([data, portfolio, alertRes, tradeRes]) => {
          if (cancelled) return;
          const s = { ...data.summary };
          if (isAll && portfolio.venues_aggregate?.equity_usdt != null) {
            s.balance = portfolio.venues_aggregate.equity_usdt;
          } else if (portfolio.total_usdt != null) {
            s.balance = portfolio.total_usdt;
          }
          if (portfolio.cash_usdt != null) s.cash_usdt = portfolio.cash_usdt;
          if (portfolio.positions_value_usdt != null) {
            s.positions_value_usdt = portfolio.positions_value_usdt;
          }
          if (portfolio.holdings) s.holdings = portfolio.holdings;
          if (portfolio.wallets) s.wallets = portfolio.wallets;
          if (portfolio.futures_equity_usdt != null) {
            s.futures_equity_usdt = portfolio.futures_equity_usdt;
          }
          setSummary(s);
          setAlerts(alertRes.items || []);
          setTrades(tradeRes.items || []);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    };
    refresh(true);
    const t = setInterval(() => refresh(false), 15000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [venueQuery, isAll]);

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="flex items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold sm:text-2xl">总览</h1>
          <p className="text-sm text-bn-muted">
            Spot + USDT-M
            {summary?.trading_mode_label ? ` · ${summary.trading_mode_label}` : loading ? " · 加载中…" : ""}
            {venueTitle ? ` · ${venueTitle}` : ""}
          </p>
        </div>
        <MonitorRadar connected={connected} />
      </div>

      <VenuesOverview />

      <div className="grid auto-rows-fr gap-3 sm:gap-4 sm:grid-cols-2 lg:grid-cols-4 lg:items-stretch">
        {summary ? (
          <PortfolioCard
            total={summary.balance}
            cashUsdt={summary.cash_usdt}
            positionsValueUsdt={summary.positions_value_usdt}
            holdings={summary.holdings}
            wallets={summary.wallets}
            futuresEquityUsdt={summary.futures_equity_usdt}
            openFuturesPositions={summary.open_futures_positions}
            winRate={summary.win_rate}
            closedWins={summary.closed_wins}
            avgPnlPct={summary.avg_pnl_pct}
            totalPnlPct={summary.total_pnl_pct}
            closedTrades={summary.closed_trades}
            openPositions={summary.open_positions}
            maxOpenPositions={summary.max_open_positions}
            remainingSlots={summary.remaining_slots}
            tradingModeLabel={summary.trading_mode_label}
          />
        ) : (
          <div className="card p-4 sm:col-span-2">
            <div className="text-xs uppercase tracking-wide text-bn-muted">总资产</div>
            <div className="mt-1 font-mono text-2xl font-semibold text-bn-yellow">—</div>
          </div>
        )}
        <AlertPreviewCard
          alertsToday={summary?.alerts_today ?? 0}
          totalAlerts={summary?.monitor?.alerts ?? 0}
          alerts={alerts}
        />
        <TradePreviewCard trades={trades} />
      </div>

      {summary?.month && <MonthProgressCard month={summary.month} />}
    </div>
  );
}
