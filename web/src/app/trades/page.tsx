"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import ListPagination, { Paginated, PageSize } from "@/components/ListPagination";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import { alertAnchor, fmtPct, fmtUsd, fmtTime, levelClass, displaySymbol, orderAnchor } from "@/lib/format";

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
  pnl_pct: number | null;
  signal_time: string;
};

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
              {(t.market || "spot") === "usdt_m" ? "USDT-M" : "SPOT"}
            </span>
            <span className={`font-mono text-sm ${sideClass(t.side)}`}>{sideLabel(t.side)}</span>
            <span className={`font-mono text-sm ${levelClass(t.alert_level)}`}>{t.alert_level}</span>
          </div>
          <div className="mt-1 font-mono text-xs text-bn-muted">{fmtTime(t.signal_time)}</div>
        </div>
        <div className="shrink-0 text-right">
          <div className="font-mono text-sm">{fmtUsd(t.cost_usdt)}</div>
          {t.pnl_pct != null ? (
            <div className={`font-mono text-xs ${t.pnl_pct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
              {fmtPct(t.pnl_pct)}
            </div>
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
  const [market, setMarket] = useState<"all" | "spot" | "usdt_m">("all");

  useEffect(() => {
    setPage(1);
  }, [pageSize, market, venueQuery]);

  useEffect(() => {
    const offset = (page - 1) * pageSize;
    const params = new URLSearchParams({
      limit: String(pageSize),
      offset: String(offset),
      venue: venueQuery,
    });
    if (market !== "all") params.set("market", market);
    apiFetch<Paginated<Trade>>(`/api/trades?${params}`).then((res) => {
      setTrades(res.items);
      setTotal(res.total);
    });
  }, [page, pageSize, market, venueQuery]);

  useEffect(() => {
    if (!trades.length || typeof window === "undefined") return;
    const hash = window.location.hash.slice(1);
    if (!hash.startsWith("order-")) return;
    const el = document.getElementById(hash);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
    el?.classList.add("ring-1", "ring-bn-yellow");
  }, [trades]);

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold sm:text-2xl">交易记录</h1>
          <p className="mt-1 text-sm text-bn-muted">
            {venueTitle} · 共 {total} 条
          </p>
        </div>
        <div className="flex gap-2">
          {(
            [
              ["all", "全部"],
              ["spot", "现货"],
              ["usdt_m", "合约"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setMarket(id)}
              className={`min-h-9 flex-1 rounded px-3 py-1.5 text-xs sm:flex-none ${
                market === id
                  ? "border border-bn-yellow/40 bg-bn-yellow/20 text-bn-yellow"
                  : "border border-bn-border text-bn-muted hover:text-bn-text"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="card overflow-hidden">
        <div className="space-y-2 p-3 md:hidden">
          {trades.map((t) => (
            <TradeMobileCard key={t.id} t={t} />
          ))}
          {!trades.length && <div className="py-12 text-center text-bn-muted">暂无交易</div>}
        </div>

        <div className="hidden touch-scroll-x md:block">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-bn-border text-left text-bn-muted">
                <th className="px-4 py-3 font-medium">时间</th>
                <th className="px-4 py-3 font-medium">告警单号</th>
                <th className="px-4 py-3 font-medium">流水单号</th>
                <th className="px-4 py-3 font-medium">币种</th>
                <th className="px-4 py-3 font-medium">交易所</th>
                <th className="px-4 py-3 font-medium">市场</th>
                <th className="px-4 py-3 font-medium">方向</th>
                <th className="px-4 py-3 font-medium">等级</th>
                <th className="px-4 py-3 font-medium">价格</th>
                <th className="px-4 py-3 font-medium">金额</th>
                <th className="px-4 py-3 font-medium">手续费</th>
                <th className="px-4 py-3 font-medium">PnL</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t) => (
                <tr
                  key={t.id}
                  id={t.order_no ? orderAnchor(t.order_no) : undefined}
                  className="border-b border-bn-border/50 hover:bg-bn-bg/50"
                >
                  <td className="px-4 py-3 font-mono text-xs text-bn-muted whitespace-nowrap">
                    {fmtTime(t.signal_time)}
                  </td>
                  <td className="px-4 py-3 font-mono text-xs whitespace-nowrap">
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
                  <td className="px-4 py-3 font-mono text-xs text-bn-yellow">{t.order_no ?? "—"}</td>
                  <td className="px-4 py-3">
                    <Link href={`/symbol/${t.symbol}`} className="font-mono hover:text-bn-yellow">
                      {displaySymbol(t.symbol)}
                    </Link>
                  </td>
                  <td className="px-4 py-3 text-xs text-bn-yellow">
                    {t.exchange || "binance"}
                  </td>
                  <td className="px-4 py-3 text-xs text-bn-muted">
                    {(t.market || "spot") === "usdt_m" ? "USDT-M" : "SPOT"}
                  </td>
                  <td className={`px-4 py-3 font-mono ${sideClass(t.side)}`}>{sideLabel(t.side)}</td>
                  <td className={`px-4 py-3 font-mono ${levelClass(t.alert_level)}`}>{t.alert_level}</td>
                  <td className="px-4 py-3 font-mono">{t.price.toPrecision(6)}</td>
                  <td className="px-4 py-3 font-mono">{fmtUsd(t.cost_usdt)}</td>
                  <td className="px-4 py-3 font-mono text-bn-muted">
                    {t.fee_usdt != null && t.fee_usdt > 0 ? fmtUsd(t.fee_usdt) : "—"}
                  </td>
                  <td className="px-4 py-3 font-mono">
                    {t.pnl_pct != null ? (
                      <span className={t.pnl_pct >= 0 ? "text-bn-green" : "text-bn-red"}>
                        {fmtPct(t.pnl_pct)}
                      </span>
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
