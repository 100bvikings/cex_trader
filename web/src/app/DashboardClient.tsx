"use client";

import { useEffect, useState } from "react";
import type { Holding } from "@/components/PortfolioCard";
import MonthProgressCard, { MonthStats } from "@/components/MonthProgressCard";
import MonitorRadar from "@/components/MonitorRadar";
import { useAlertWs } from "@/hooks/useAlertWs";
import { AlertItem } from "@/components/AlertCard";
import {
  AlertPreviewCard,
  TradePreview,
  TradePreviewCard,
} from "@/components/DashboardPreviewCards";
import PortfolioAssetsPanel from "@/components/PortfolioAssetsPanel";
import SignalSourcesPanel from "@/components/SignalSourcesPanel";
import VenuesOverview from "@/components/VenuesOverview";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import { shanghaiTodayKey } from "@/lib/format";
import type { SignalSourceStatus } from "@/lib/signalSources";

export type DashboardSummary = {
  balance: number;
  cash_usdt: number;
  positions_value_usdt: number;
  holdings: Holding[];
  wallets?: { spot: number; usdt_m: number };
  spot_equity_usdt?: number;
  futures_equity_usdt?: number;
  open_positions: number | null;
  open_futures_positions?: number | null;
  max_open_positions: number;
  remaining_slots: number | null;
  alerts_today: number;
  alerts_total?: number;
  win_rate: number | null;
  closed_wins?: number | null;
  avg_pnl_pct: number | null;
  avg_win_usdt?: number | null;
  avg_loss_usdt?: number | null;
  expectancy_usdt?: number | null;
  win_rate_basis?: string;
  total_pnl_pct?: number | null;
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
    signal_sources?: SignalSourceStatus[];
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
  const { venueQuery } = useVenue();
  const venueTitle = useVenueTitle();
  const [summary, setSummary] = useState<DashboardSummary | null>(initialBootstrap?.summary ?? null);
  const [alerts, setAlerts] = useState<AlertItem[]>(initialBootstrap?.alerts.items ?? []);
  const [alertsTotal, setAlertsTotal] = useState<number>(initialBootstrap?.alerts.total ?? 0);
  const [trades, setTrades] = useState<TradePreview[]>(initialBootstrap?.trades.items ?? []);

  const [loading, setLoading] = useState(!initialBootstrap);

  useEffect(() => {
    let cancelled = false;
    const refresh = (showLoading = false) => {
      if (showLoading) setLoading(true);
      // 告警/成交按顶部 venue；资产卡片由 PortfolioAssetsPanel 按所/Tab 单独拉取
      const today = shanghaiTodayKey();
      // 分接口拉取：告警/成交失败不阻断总览主体
      const boot = apiFetch<DashboardBootstrap>(
        `/api/dashboard/bootstrap?alerts_limit=20&trades_limit=20&venue=${encodeURIComponent(venueQuery)}`,
      )
        .then((data) => {
          if (cancelled) return;
          setSummary(data.summary);
          if (data.alerts?.items?.length) {
            const todayItems = [...data.alerts.items].sort(
              (a, b) =>
                new Date(b.signal_time).getTime() - new Date(a.signal_time).getTime(),
            );
            setAlerts(todayItems);
            setAlertsTotal(
              typeof data.alerts.total === "number"
                ? data.alerts.total
                : data.summary?.alerts_today ?? todayItems.length,
            );
          }
          if (data.trades?.items) setTrades(data.trades.items);
        })
        .catch(() => {});

      const al = apiFetch<{ items: AlertItem[]; total: number }>(
        `/api/alerts?limit=20&offset=0&venue=${encodeURIComponent(venueQuery)}&start_date=${today}&end_date=${today}`,
      )
        .then((alertRes) => {
          if (cancelled) return;
          const todayItems = [...(alertRes.items || [])].sort(
            (a, b) =>
              new Date(b.signal_time).getTime() - new Date(a.signal_time).getTime(),
          );
          setAlerts(todayItems);
          setAlertsTotal(
            typeof alertRes.total === "number" ? alertRes.total : todayItems.length,
          );
        })
        .catch(() => {});

      const tr = apiFetch<{ items: TradePreview[] }>(
        `/api/trades?limit=20&offset=0&venue=${encodeURIComponent(venueQuery)}`,
      )
        .then((tradeRes) => {
          if (cancelled) return;
          setTrades(tradeRes.items || []);
        })
        .catch(() => {});

      Promise.allSettled([boot, al, tr]).finally(() => {
        if (!cancelled) setLoading(false);
      });
    };
    refresh(true);
    const t = setInterval(() => refresh(false), 15000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [venueQuery]);

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="space-y-2">
        <div className="flex items-end justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-xl font-semibold sm:text-2xl">总览</h1>
            <p className="text-sm text-bn-muted">
              币安 USDT-M 合约
              {summary?.trading_mode_label ? ` · ${summary.trading_mode_label}` : loading ? " · 加载中…" : ""}
              {venueTitle ? ` · ${venueTitle}` : ""}
            </p>
          </div>
          <MonitorRadar connected={connected} />
        </div>
        <SignalSourcesPanel sources={summary?.monitor?.signal_sources ?? []} />
      </div>

      <VenuesOverview />

      <div className="grid auto-rows-fr gap-3 sm:gap-4 sm:grid-cols-2 lg:grid-cols-4 lg:items-stretch">
        <PortfolioAssetsPanel tradingModeLabel={summary?.trading_mode_label} />
        <AlertPreviewCard
          alertsToday={summary?.alerts_today ?? 0}
          totalAlerts={alertsTotal}
          alerts={alerts}
        />
        <TradePreviewCard trades={trades} />
      </div>

      {summary?.month && <MonthProgressCard month={summary.month} />}
    </div>
  );
}
