"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import SymbolChart, { ChartPayload } from "@/components/SymbolChart";
import AlertCard, { AlertItem } from "@/components/AlertCard";
import { useVenue } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import { fetchChartProgressive, getCachedChart, prefetchChart } from "@/lib/chartCache";
import { displaySymbol, fmtPct, fmtPrice, fmtTime, tradingPair } from "@/lib/format";
import Link from "next/link";

const CHART_INTERVALS = ["1m", "5m", "15m", "1h", "4h"] as const;

type SymbolDetail = {
  symbol: string;
  snapshot: Record<string, unknown> | null;
  alerts: AlertItem[];
  trades: Record<string, unknown>[];
};

type SymbolTicker = {
  symbol: string;
  price: number;
  change_24h_pct: number;
  high_24h: number;
  low_24h: number;
  quote_volume_24h: number;
};

function ChartSkeleton() {
  return (
    <div className="card animate-pulse p-4">
      <div className="mb-3 flex gap-4">
        {Array.from({ length: 5 }).map((_, i) => (
          <div key={i} className="h-6 w-12 rounded bg-bn-bg" />
        ))}
      </div>
      <div className="h-[280px] rounded bg-bn-bg/80 sm:h-[420px]" />
      <div className="mt-3 grid grid-cols-4 gap-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="h-8 rounded bg-bn-bg/60" />
        ))}
      </div>
    </div>
  );
}

function PanelSkeleton({ title }: { title: string }) {
  return (
    <div className="card p-4">
      <h2 className="mb-3 font-medium">{title}</h2>
      <div className="animate-pulse space-y-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="h-14 rounded bg-bn-bg/80" />
        ))}
      </div>
    </div>
  );
}

export default function SymbolPage() {
  const params = useParams();
  const { venueQuery } = useVenue();
  const symbol = tradingPair(String(params.symbol || ""));
  const [detail, setDetail] = useState<SymbolDetail | null>(null);
  const [ticker, setTicker] = useState<SymbolTicker | null>(null);
  const [chart, setChart] = useState<ChartPayload | null>(null);
  const [chartLoading, setChartLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(true);
  const [interval, setInterval_] = useState("5m");
  const [market, setMarket] = useState<"spot" | "usdt_m">("spot");
  const [focusTime, setFocusTime] = useState<number | null>(null);
  const [selectedAlertId, setSelectedAlertId] = useState<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!symbol) return;
    setDetailLoading(true);
    apiFetch<SymbolDetail>(
      `/api/symbols/${symbol}?venue=${encodeURIComponent(venueQuery)}`,
    )
      .then(setDetail)
      .finally(() => setDetailLoading(false));
  }, [symbol, venueQuery]);

  useEffect(() => {
    if (!symbol) return;
    let cancelled = false;
    const loadTicker = () => {
      apiFetch<SymbolTicker>(
        `/api/symbols/${symbol}/ticker?venue=${encodeURIComponent(venueQuery)}`,
      )
        .then((data) => {
          if (!cancelled) setTicker(data);
        })
        .catch(() => {});
    };
    loadTicker();
    const timer = setInterval(loadTicker, 5000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [symbol, venueQuery]);

  const loadChart = useCallback(
    (iv: string, mkt: "spot" | "usdt_m") => {
      if (!symbol) return;
      abortRef.current?.abort();
      const ac = new AbortController();
      abortRef.current = ac;

      const cached = getCachedChart(symbol, iv, mkt, venueQuery);
      if (cached) {
        setChart(cached);
        setChartLoading(false);
      } else {
        setChartLoading(true);
      }

      fetchChartProgressive(
        symbol,
        iv,
        (partial) => {
          if (!ac.signal.aborted) {
            setChart(partial);
            setChartLoading(false);
          }
        },
        ac.signal,
        mkt,
        venueQuery,
      )
        .then((data) => {
          if (!ac.signal.aborted) setChart(data);
        })
        .catch(() => {
          if (!ac.signal.aborted && !cached) setChart(null);
        })
        .finally(() => {
          if (!ac.signal.aborted) setChartLoading(false);
        });
    },
    [symbol, venueQuery],
  );

  useEffect(() => {
    loadChart(interval, market);
    return () => abortRef.current?.abort();
  }, [symbol, interval, market, loadChart]);

  useEffect(() => {
    if (!symbol) return;
    CHART_INTERVALS.forEach((iv) => {
      if (iv !== interval) prefetchChart(symbol, iv, market, venueQuery);
    });
  }, [symbol, interval, market, venueQuery]);

  const handleFocusAlert = (alert: AlertItem) => {
    setSelectedAlertId(alert.id ?? null);
    setFocusTime(Math.floor(new Date(alert.signal_time).getTime() / 1000));
  };

  const showSkeleton = chartLoading && !chart;

  const snapshotPrice =
    ticker?.price ??
    (detail?.snapshot?.price != null ? Number(detail.snapshot.price) : null);
  const change24h =
    ticker?.change_24h_pct ??
    (detail?.snapshot?.change_24h_pct != null ? Number(detail.snapshot.change_24h_pct) : null);

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 sm:gap-x-4">
            <h1 className="font-mono text-xl font-bold text-bn-yellow sm:text-2xl">
              {displaySymbol(symbol)}
            </h1>
            {snapshotPrice != null && (
              <span className="font-mono text-xl font-semibold text-bn-text sm:text-2xl">
                ${fmtPrice(snapshotPrice)}
              </span>
            )}
            {change24h != null && (
              <span
                className={`font-mono text-sm font-medium ${
                  change24h >= 0 ? "text-bn-green" : "text-bn-red"
                }`}
              >
                {fmtPct(change24h)} <span className="text-bn-muted">24h</span>
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-bn-muted sm:text-sm">
            EMA / RSI / MACD · 动量 5m
            {ticker ? " · 5s 刷新" : ""}
          </p>
        </div>
        <div className="flex w-full flex-col gap-2 sm:w-auto sm:items-end">
          <div className="flex gap-2">
            {(
              [
                ["spot", "现货"],
                ["usdt_m", "永续"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setMarket(id)}
                className={`min-h-9 flex-1 rounded px-3 py-1.5 text-sm sm:flex-none ${
                  market === id ? "bg-bn-yellow text-bn-bg" : "bg-bn-panel text-bn-muted"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="mobile-nav-scroll flex gap-2 overflow-x-auto pb-0.5">
            {CHART_INTERVALS.map((iv) => (
              <button
                key={iv}
                type="button"
                onMouseEnter={() => symbol && prefetchChart(symbol, iv, market, venueQuery)}
                onClick={() => setInterval_(iv)}
                className={`min-h-9 shrink-0 rounded px-3 py-1.5 text-sm ${
                  interval === iv ? "bg-bn-yellow text-bn-bg" : "bg-bn-panel text-bn-muted"
                }`}
              >
                {iv}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="relative">
        {chartLoading && chart && (
          <div className="pointer-events-none absolute inset-0 z-10 flex items-start justify-center bg-bn-bg/30 pt-4">
            <span className="rounded bg-bn-panel/90 px-3 py-1 text-xs text-bn-muted">更新 K 线…</span>
          </div>
        )}
        {showSkeleton ? (
          <ChartSkeleton />
        ) : (
          <div className={chartLoading && chart ? "opacity-80 transition-opacity" : ""}>
            <SymbolChart data={chart} focusTime={focusTime} />
          </div>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {detailLoading ? (
          <PanelSkeleton title="告警历史" />
        ) : (
          <div className="card p-4">
            <h2 className="mb-1 font-medium">告警历史</h2>
            <p className="mb-3 text-xs text-bn-muted">点击卡片定位到 K 线对应时刻</p>
            <div className="space-y-3">
              {detail?.alerts.map((a) => (
                <AlertCard
                  key={a.id ?? a.signal_time}
                  alert={a}
                  selected={selectedAlertId === a.id}
                  onFocus={handleFocusAlert}
                />
              ))}
              {!detail?.alerts.length && <div className="py-8 text-center text-sm text-bn-muted">暂无</div>}
            </div>
          </div>
        )}

        {detailLoading ? (
          <PanelSkeleton title="交易记录" />
        ) : (
          <div className="card p-4">
            <h2 className="mb-3 font-medium">交易记录</h2>
            <div className="space-y-2 text-sm font-mono">
              {detail?.trades.map((t) => (
                <div
                  key={String(t.id)}
                  className="flex flex-wrap items-center justify-between gap-2 rounded border border-bn-border bg-bn-bg px-3 py-2"
                >
                  <span className={t.side === "buy" ? "text-bn-green" : "text-bn-red"}>
                    {String(t.side).toUpperCase()}
                  </span>
                  {t.order_no ? (
                    <Link
                      href={`/trades#order-${encodeURIComponent(String(t.order_no))}`}
                      className="text-xs text-bn-yellow hover:underline"
                    >
                      {String(t.order_no)}
                    </Link>
                  ) : null}
                  <span>{Number(t.price).toPrecision(6)}</span>
                  <span className="text-bn-muted">{fmtTime(String(t.signal_time))}</span>
                </div>
              ))}
              {!detail?.trades.length && <div className="py-8 text-center text-bn-muted">暂无</div>}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
