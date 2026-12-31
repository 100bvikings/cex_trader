"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import ListPagination, { Paginated, PageSize } from "@/components/ListPagination";
import TradePnl from "@/components/TradePnl";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import {
  alertAnchor,
  fmtUsd,
  fmtTime,
  levelClass,
  displaySymbol,
  orderAnchor,
  tradingPair,
} from "@/lib/format";

type Trade = {
  id: number;
  order_no: string;
  alert_no?: string | null;
  symbol: string;
  market?: string;
  exchange?: string;
  side: string;
  price: number;
  cost_usdt: number;
  fee_usdt?: number;
  alert_level: string;
  pnl_usdt?: number | null;
  pnl_pct: number | null;
  signal_time: string;
};

// 表格较宽时把盈亏列固定在右侧，无需横向滚动即可看到。
const PINNED_CELL = "sticky right-0 bg-bn-panel shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.8)]";

function sideLabel(side: string) {
  const map: Record<string, string> = {
    buy: "买入",
    sell: "卖出",
    open_long: "开多",
    open_short: "开空",
    close_long: "平多",
    close_short: "平空",
  };
  return map[side] || side;
}

function sideClass(side: string) {
  return side.includes("short") || side === "sell" ? "text-bn-red" : "text-bn-green";
}

function TradeMobileCard({ t }: { t: Trade }) {
  return (
    <article
      id={t.order_no ? orderAnchor(t.order_no) : undefined}
      className="rounded-lg border border-bn-border/80 bg-bn-bg/40 p-3"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Link href={`/symbol/${t.symbol}`} className="font-mono font-semibold hover:text-bn-yellow">
              {displaySymbol(t.symbol)}
            </Link>
            {t.exchange && (
              <span className="rounded bg-bn-yellow/10 px-1.5 py-0.5 text-[10px] text-bn-yellow">
                {t.exchange}
              </span>
            )}
            <span className="rounded bg-bn-bg px-1.5 py-0.5 text-[10px] text-bn-muted">
              USDT-M
            </span>
            <span className={`font-mono text-sm ${sideClass(t.side)}`}>{sideLabel(t.side)}</span>
            <span className={`font-mono text-sm ${levelClass(t.alert_level)}`}>{t.alert_level}</span>
          </div>
          <div className="mt-1 font-mono text-xs text-bn-muted">{fmtTime(t.signal_time)}</div>
        </div>
        <div className="shrink-0 text-right">
          <div className="font-mono text-sm">{fmtUsd(t.cost_usdt)}</div>
          {t.pnl_usdt != null || t.pnl_pct != null ? (
            <TradePnl amount={t.pnl_usdt} pct={t.pnl_pct} variant="mobile" />
          ) : (
            <div className="font-mono text-xs text-bn-muted">—</div>
          )}
        </div>
      </div>
      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-bn-muted">
        <div>
          价格 <span className="font-mono text-bn-text">{t.price.toPrecision(6)}</span>
        </div>
        <div>
          手续费{" "}
          <span className="font-mono text-bn-text">
            {t.fee_usdt != null && t.fee_usdt > 0 ? fmtUsd(t.fee_usdt) : "—"}
          </span>
        </div>
        <div className="col-span-2 truncate">
          流水 <span className="font-mono text-bn-yellow">{t.order_no ?? "—"}</span>
        </div>
        <div className="col-span-2 truncate">
          告警{" "}
          {t.alert_no ? (
            <Link href={`/alerts#${alertAnchor(t.alert_no)}`} className="font-mono text-bn-yellow hover:underline">
              {t.alert_no}
            </Link>
          ) : (
            <span className="font-mono">—</span>
          )}
        </div>
      </div>
    </article>
  );
}

export default function TradesPage() {
  const { venueQuery } = useVenue();
  const venueTitle = useVenueTitle();
  const [trades, setTrades] = useState<Trade[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(10);
  const [symbolInput, setSymbolInput] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [appliedSymbol, setAppliedSymbol] = useState("");
  const [appliedStart, setAppliedStart] = useState("");
  const [appliedEnd, setAppliedEnd] = useState("");

  useEffect(() => {
    setPage(1);
  }, [pageSize, venueQuery, appliedSymbol, appliedStart, appliedEnd]);

  useEffect(() => {
    const offset = (page - 1) * pageSize;
    const params = new URLSearchParams({
      limit: String(pageSize),
      offset: String(offset),
      venue: venueQuery,
      market: "usdt_m",
    });
    if (appliedSymbol) params.set("symbol", appliedSymbol);
    if (appliedStart) params.set("start_date", appliedStart);
    if (appliedEnd) params.set("end_date", appliedEnd);
    apiFetch<Paginated<Trade>>(`/api/trades?${params}`).then((res) => {
      setTrades(res.items);
      setTotal(res.total);
    });
  }, [page, pageSize, venueQuery, appliedSymbol, appliedStart, appliedEnd]);

  useEffect(() => {
    if (!trades.length || typeof window === "undefined") return;
    const hash = window.location.hash.slice(1);
    if (!hash.startsWith("order-")) return;
    const el = document.getElementById(hash);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
    el?.classList.add("ring-1", "ring-bn-yellow");
  }, [trades]);

  function applyFilters() {
    const sym = symbolInput.trim();
    setAppliedSymbol(sym ? tradingPair(sym) : "");
    setAppliedStart(startDate.trim());
    setAppliedEnd(endDate.trim());
  }

  function clearFilters() {
    setSymbolInput("");
    setStartDate("");
    setEndDate("");
    setAppliedSymbol("");
    setAppliedStart("");
    setAppliedEnd("");
  }

  const hasFilters = Boolean(appliedSymbol || appliedStart || appliedEnd);

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold sm:text-2xl">交易记录</h1>
          <p className="mt-1 text-sm text-bn-muted">
            {venueTitle} · 共 {total} 条
            {hasFilters ? "（已筛选）" : ""}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            className="min-h-9 flex-1 rounded border border-bn-yellow/40 bg-bn-yellow/20 px-3 py-1.5 text-xs text-bn-yellow sm:flex-none"
          >
            合约
          </button>
        </div>
      </div>

      <div className="card p-3 sm:p-4">
        <form
          className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            applyFilters();
          }}
        >
          <label className="flex min-w-[8rem] flex-1 flex-col gap-1 text-xs text-bn-muted">
            币种
            <input
              type="text"
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value)}
              placeholder="如 OG / OGUSDT"
              className="min-h-9 rounded border border-bn-border bg-bn-bg px-3 py-1.5 font-mono text-sm text-bn-text outline-none focus:border-bn-yellow/50"
            />
          </label>
          <label className="flex min-w-[9rem] flex-col gap-1 text-xs text-bn-muted">
            开始日期
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="min-h-9 rounded border border-bn-border bg-bn-bg px-3 py-1.5 font-mono text-sm text-bn-text outline-none focus:border-bn-yellow/50"
            />
          </label>
          <label className="flex min-w-[9rem] flex-col gap-1 text-xs text-bn-muted">
            结束日期
            <input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="min-h-9 rounded border border-bn-border bg-bn-bg px-3 py-1.5 font-mono text-sm text-bn-text outline-none focus:border-bn-yellow/50"
            />
          </label>
          <div className="flex gap-2">
            <button
              type="submit"
              className="min-h-9 flex-1 rounded bg-bn-yellow px-4 py-1.5 text-sm text-bn-bg sm:flex-none"
            >
              查询
            </button>
            <button
              type="button"
              onClick={clearFilters}
              className="min-h-9 flex-1 rounded border border-bn-border px-4 py-1.5 text-sm text-bn-muted sm:flex-none"
            >
              重置
            </button>
          </div>
        </form>
        <p className="mt-2 text-[11px] text-bn-muted">日期按北京时间自然日筛选</p>
      </div>

      <div className="card overflow-hidden">
        <div className="space-y-2 p-3 md:hidden">
          {trades.map((t) => (
            <TradeMobileCard key={t.id} t={t} />
          ))}
          {!trades.length && <div className="py-12 text-center text-bn-muted">暂无交易</div>}
        </div>

        <div className="hidden touch-scroll-x md:block">
          <table className="w-full whitespace-nowrap text-sm">
            <thead>
              <tr className="border-b border-bn-border text-left text-bn-muted">
                <th className="px-3 py-3 font-medium">时间</th>
                <th className="px-3 py-3 font-medium">告警单号</th>
                <th className="px-3 py-3 font-medium">流水单号</th>
                <th className="px-3 py-3 font-medium">币种</th>
                <th className="px-3 py-3 font-medium">交易所</th>
                <th className="px-3 py-3 font-medium">市场</th>
                <th className="px-3 py-3 font-medium">方向</th>
                <th className="px-3 py-3 font-medium">等级</th>
                <th className="px-3 py-3 font-medium">价格</th>
                <th className="px-3 py-3 font-medium">金额</th>
                <th className="px-3 py-3 font-medium">手续费</th>
                <th className={`${PINNED_CELL} px-3 py-3 font-medium`}>PnL</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t) => (
                <tr
                  key={t.id}
                  id={t.order_no ? orderAnchor(t.order_no) : undefined}
                  className="border-b border-bn-border/50 hover:bg-bn-bg/50"
                >
                  <td className="px-3 py-3 font-mono text-xs text-bn-muted whitespace-nowrap">
                    {fmtTime(t.signal_time)}
                  </td>
                  <td className="px-3 py-3 font-mono text-xs whitespace-nowrap">
                    {t.alert_no ? (
                      <Link
                        href={`/alerts#${alertAnchor(t.alert_no)}`}
                        className="text-bn-yellow hover:underline"
                        title={t.alert_no}
                      >
                        {t.alert_no}
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="px-3 py-3 font-mono text-xs text-bn-yellow">{t.order_no ?? "—"}</td>
                  <td className="px-3 py-3">
                    <Link href={`/symbol/${t.symbol}`} className="font-mono hover:text-bn-yellow">
                      {displaySymbol(t.symbol)}
                    </Link>
                  </td>
                  <td className="px-3 py-3 text-xs text-bn-yellow">
                    {t.exchange || "binance"}
                  </td>
                  <td className="px-3 py-3 text-xs text-bn-muted">
                    USDT-M
                  </td>
                  <td className={`px-3 py-3 font-mono ${sideClass(t.side)}`}>{sideLabel(t.side)}</td>
                  <td className={`px-3 py-3 font-mono ${levelClass(t.alert_level)}`}>{t.alert_level}</td>
                  <td className="px-3 py-3 font-mono">{t.price.toPrecision(6)}</td>
                  <td className="px-3 py-3 font-mono">{fmtUsd(t.cost_usdt)}</td>
                  <td className="px-3 py-3 font-mono text-bn-muted">
                    {t.fee_usdt != null && t.fee_usdt > 0 ? fmtUsd(t.fee_usdt) : "—"}
                  </td>
                  <td className={`${PINNED_CELL} px-3 py-3 font-mono`}>
                    {t.pnl_usdt != null || t.pnl_pct != null ? (
                      <TradePnl amount={t.pnl_usdt} pct={t.pnl_pct} />
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!trades.length && <div className="py-12 text-center text-bn-muted">暂无交易</div>}
        </div>
        <ListPagination
          page={page}
          pageSize={pageSize}
          total={total}
          onPageChange={setPage}
          onPageSizeChange={setPageSize}
        />
      </div>
    </div>
  );
}
