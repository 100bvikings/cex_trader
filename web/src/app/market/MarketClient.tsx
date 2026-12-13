"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import HotRadarTicker from "@/components/HotRadarTicker";
import ListPagination, { PageSize } from "@/components/ListPagination";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import { prefetchChart } from "@/lib/chartCache";
import { displaySymbol, fmtCap, fmtPct, fmtPrice, fmtTime } from "@/lib/format";
import { defaultSortForTab, MARKET_TABS, MarketTabId, tabMeta } from "@/lib/marketSectors";
import type { MarketQuote, SortDir, SortKey } from "@/app/market/types";

type QuotesPage = {
  items: MarketQuote[];
  total: number;
  limit: number;
  offset: number;
};

const COLUMNS: { key: SortKey; label: string }[] = [
  { key: "symbol", label: "币种" },
  { key: "market_cap_usdt", label: "市值" },
  { key: "price", label: "价格" },
  { key: "atl_price", label: "最低" },
  { key: "ath_price", label: "最高" },
  { key: "from_ath_pct", label: "距高" },
  { key: "change_1m_pct", label: "1m" },
  { key: "change_5m_pct", label: "5m" },
  { key: "change_1h_pct", label: "1h" },
  { key: "change_24h_pct", label: "24h" },
  { key: "quote_volume_24h", label: "24h额" },
  { key: "updated_at", label: "更新" },
];

function fmtVolume(v: number) {
  if (v >= 1_000_000_000) return `${(v / 1_000_000_000).toFixed(2)}B`;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(2)}K`;
  return v.toFixed(0);
}

function fromAthPct(q: MarketQuote): number | null {
  if (q.from_ath_pct != null) return q.from_ath_pct;
  if (q.ath_price == null || q.ath_price <= 0) return null;
  return (q.price / q.ath_price - 1) * 100;
}

function defaultDir(key: SortKey): SortDir {
  return key === "symbol" ? "asc" : "desc";
}

function SortHeader({
  label,
  active,
  dir,
  onClick,
}: {
  label: string;
  active: boolean;
  dir: SortDir;
  onClick: () => void;
}) {
  return (
    <th className="px-3 py-3 font-medium whitespace-nowrap">
      <button
        type="button"
        onClick={onClick}
        className={`inline-flex items-center gap-1 transition hover:text-bn-text ${
          active ? "text-bn-yellow" : ""
        }`}
      >
        {label}
        <span className="font-mono text-[10px] text-bn-muted">
          {active ? (dir === "asc" ? "↑" : "↓") : "↕"}
        </span>
      </button>
    </th>
  );
}

function TableSkeleton() {
  return (
    <div className="animate-pulse space-y-2 p-4">
      {Array.from({ length: 8 }).map((_, i) => (
        <div key={i} className="h-10 rounded bg-bn-bg/80" />
      ))}
    </div>
  );
}

export default function MarketClient({
  initialHot,
  initialPage,
}: {
  initialHot?: MarketQuote[];
  initialPage?: QuotesPage | null;
}) {
  const router = useRouter();
  const { venueQuery } = useVenue();
  const venueTitle = useVenueTitle();
  const [tickerQuotes, setTickerQuotes] = useState<MarketQuote[]>(initialHot ?? []);
  const [pageData, setPageData] = useState<QuotesPage | null>(initialPage ?? null);
  const [loading, setLoading] = useState(!initialPage);
  const [tab, setTab] = useState<MarketTabId>("all");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("change_5m_pct");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(10);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search), 300);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => {
    const hotUrl = `/api/market/hot?limit=40&venue=${encodeURIComponent(venueQuery)}`;
    apiFetch<MarketQuote[]>(hotUrl)
      .then(setTickerQuotes)
      .catch(() => {});
    const t = setInterval(() => {
      apiFetch<MarketQuote[]>(hotUrl)
        .then(setTickerQuotes)
        .catch(() => {});
    }, 10000);
    return () => clearInterval(t);
  }, [venueQuery]);

  const loadPage = useCallback(() => {
    const offset = (page - 1) * pageSize;
    const params = new URLSearchParams({
      market: "usdt_m",
      tab,
      order_by: sortKey,
      order_dir: sortDir,
      limit: String(pageSize),
      offset: String(offset),
      venue: venueQuery,
    });
    if (debouncedSearch.trim()) params.set("q", debouncedSearch.trim());
    setLoading(true);
    apiFetch<QuotesPage>(`/api/market/quotes?${params}`)
      .then(setPageData)
      .catch(() => setPageData({ items: [], total: 0, limit: pageSize, offset }))
      .finally(() => setLoading(false));
  }, [tab, sortKey, sortDir, page, pageSize, debouncedSearch, venueQuery]);

  useEffect(() => {
    loadPage();
    const t = setInterval(loadPage, 15000);
    return () => clearInterval(t);
  }, [loadPage]);

  useEffect(() => {
    setPage(1);
  }, [sortKey, sortDir, pageSize, debouncedSearch, tab, venueQuery]);

  useEffect(() => {
    const next = defaultSortForTab(tab);
    setSortKey(next.key);
    setSortDir(next.dir);
  }, [tab]);

  const tickerItems = useMemo(
    () =>
      tickerQuotes.map((q, i) => ({
        symbol: q.symbol,
        change_24h_pct: q.change_24h_pct,
        rank: i + 1,
      })),
    [tickerQuotes]
  );

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(defaultDir(key));
    }
  };

  const activeTab = tabMeta(tab);
  const rows = pageData?.items ?? [];
  const total = pageData?.total ?? 0;

  return (
    <div className="space-y-6">
      <HotRadarTicker items={tickerItems} />

      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between sm:gap-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold sm:text-2xl">行情</h1>
          <p className="mt-1 text-xs text-bn-muted sm:text-sm">
            {venueTitle} · {activeTab.desc} · 行情按所选交易所隔离
          </p>
        </div>
        <input
          type="search"
          placeholder="搜索币种 / 股票…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="min-h-11 w-full rounded border border-bn-border bg-bn-bg px-3 py-2.5 text-base sm:min-h-0 sm:max-w-xs sm:text-sm"
        />
      </div>

      <div className="mobile-nav-scroll -mx-1 flex gap-2 overflow-x-auto border-b border-bn-border px-1 pb-1">
        {MARKET_TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={`shrink-0 rounded-t px-3 py-2 text-sm transition sm:px-4 ${
              tab === t.id ? "bg-bn-panel text-bn-yellow" : "text-bn-muted hover:text-bn-text"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="card overflow-hidden">
        <div className="border-b border-bn-border px-4 py-2 text-xs text-bn-muted">
          {activeTab.label} · 显示 {total} 条 · 顶部滚动条 5m Top 40
        </div>

        {loading && !pageData ? (
          <TableSkeleton />
        ) : !rows.length ? (
          <div className="py-16 text-center text-sm text-bn-muted">当前板块无匹配币种</div>
        ) : (
          <>
            <div className={`space-y-2 p-3 md:hidden ${loading ? "opacity-60" : ""}`}>
              {rows.map((q, index) => {
                const rank = (page - 1) * pageSize + index + 1;
                const vsAth = fromAthPct(q);
                return (
                  <button
                    key={q.symbol}
                    type="button"
                    onClick={() => router.push(`/symbol/${q.symbol}`)}
                    onMouseEnter={() => prefetchChart(q.symbol, "5m", "usdt_m", venueQuery)}
                    className="flex w-full items-start justify-between gap-3 rounded-lg border border-bn-border/80 bg-bn-bg/40 p-3 text-left"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs text-bn-muted">#{rank}</span>
                        <span className="truncate font-mono font-semibold">{displaySymbol(q.symbol)}</span>
                      </div>
                      <div className="mt-2 grid grid-cols-3 gap-2 text-xs">
                        <div>
                          <div className="text-bn-muted">5m</div>
                          <div className={`font-mono ${q.change_5m_pct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
                            {fmtPct(q.change_5m_pct)}
                          </div>
                        </div>
                        <div>
                          <div className="text-bn-muted">1h</div>
                          <div className={`font-mono ${q.change_1h_pct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
                            {fmtPct(q.change_1h_pct)}
                          </div>
                        </div>
                        <div>
                          <div className="text-bn-muted">24h</div>
                          <div
                            className={`font-mono ${(q.change_24h_pct ?? 0) >= 0 ? "text-bn-green" : "text-bn-red"}`}
                          >
                            {fmtPct(q.change_24h_pct ?? 0)}
                          </div>
                        </div>
                      </div>
                    </div>
                    <div className="shrink-0 text-right">
                      <div className="font-mono text-sm">${fmtPrice(q.price)}</div>
                      <div className="mt-1 font-mono text-xs text-bn-muted">
                        {q.market_cap_usdt != null ? `$${fmtCap(q.market_cap_usdt)}` : "—"}
                      </div>
                      <div
                        className={`mt-1 font-mono text-xs ${
                          vsAth == null ? "text-bn-muted" : vsAth >= 0 ? "text-bn-green" : "text-bn-red"
                        }`}
                      >
                        距高 {vsAth != null ? fmtPct(vsAth) : "—"}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            <div className={`hidden touch-scroll-x md:block ${loading ? "opacity-60" : ""}`}>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-bn-border text-left text-xs text-bn-muted">
                    <th className="px-3 py-3 font-medium w-10">#</th>
                    {COLUMNS.map((col) => (
                      <SortHeader
                        key={col.key}
                        label={col.label}
                        active={sortKey === col.key}
                        dir={sortDir}
                        onClick={() => handleSort(col.key)}
                      />
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((q, index) => {
                    const rank = (page - 1) * pageSize + index + 1;
                    const vsAth = fromAthPct(q);
                    return (
                      <tr
                        key={q.symbol}
                        role="link"
                        tabIndex={0}
                        onMouseEnter={() => prefetchChart(q.symbol, "5m", "usdt_m", venueQuery)}
                        onClick={() => router.push(`/symbol/${q.symbol}`)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            router.push(`/symbol/${q.symbol}`);
                          }
                        }}
                        className="cursor-pointer border-b border-bn-border/50 transition hover:bg-bn-bg/50"
                      >
                        <td className="px-3 py-2.5 font-mono text-xs text-bn-muted">{rank}</td>
                        <td className="px-3 py-2.5">
                          <Link
                            href={`/symbol/${q.symbol}`}
                            className="font-mono font-medium hover:text-bn-yellow"
                            onClick={(e) => e.stopPropagation()}
                          >
                            {displaySymbol(q.symbol)}
                          </Link>
                        </td>
                        <td className="px-3 py-2.5 font-mono text-bn-muted whitespace-nowrap">
                          {q.market_cap_usdt != null ? `$${fmtCap(q.market_cap_usdt)}` : "—"}
                        </td>
                        <td className="px-3 py-2.5 font-mono whitespace-nowrap">${fmtPrice(q.price)}</td>
                        <td className="px-3 py-2.5 font-mono text-bn-muted whitespace-nowrap">
                          {q.atl_price != null ? `$${fmtPrice(q.atl_price)}` : "—"}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-bn-muted whitespace-nowrap">
                          {q.ath_price != null ? `$${fmtPrice(q.ath_price)}` : "—"}
                        </td>
                        <td
                          className={`px-3 py-2.5 font-mono whitespace-nowrap ${
                            vsAth == null ? "text-bn-muted" : vsAth >= 0 ? "text-bn-green" : "text-bn-red"
                          }`}
                        >
                          {vsAth != null ? fmtPct(vsAth) : "—"}
                        </td>
                        <td
                          className={`px-3 py-2.5 font-mono ${
                            q.change_1m_pct >= 0 ? "text-bn-green" : "text-bn-red"
                          }`}
                        >
                          {fmtPct(q.change_1m_pct ?? 0)}
                        </td>
                        <td
                          className={`px-3 py-2.5 font-mono ${
                            q.change_5m_pct >= 0 ? "text-bn-green" : "text-bn-red"
                          }`}
                        >
                          {fmtPct(q.change_5m_pct)}
                        </td>
                        <td
                          className={`px-3 py-2.5 font-mono ${
                            q.change_1h_pct >= 0 ? "text-bn-green" : "text-bn-red"
                          }`}
                        >
                          {fmtPct(q.change_1h_pct)}
                        </td>
                        <td
                          className={`px-3 py-2.5 font-mono ${
                            (q.change_24h_pct ?? 0) >= 0 ? "text-bn-green" : "text-bn-red"
                          }`}
                        >
                          {fmtPct(q.change_24h_pct ?? 0)}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-bn-muted whitespace-nowrap">
                          {fmtVolume(q.quote_volume_24h)}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-xs text-bn-muted whitespace-nowrap">
                          {fmtTime(q.updated_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <ListPagination
              page={page}
              pageSize={pageSize}
              total={total}
              onPageChange={setPage}
              onPageSizeChange={setPageSize}
            />
          </>
        )}
      </div>
    </div>
  );
}
