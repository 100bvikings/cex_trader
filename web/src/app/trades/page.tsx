"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import ListPagination, { Paginated, PageSize } from "@/components/ListPagination";
import { apiFetch } from "@/lib/api";
import { alertAnchor, fmtPct, fmtUsd, fmtTime, levelClass, displaySymbol, orderAnchor } from "@/lib/format";

type Trade = {
  id: number;
  order_no: string;
  alert_no?: string | null;
  symbol: string;
  market?: string;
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

export default function TradesPage() {
  const [trades, setTrades] = useState<Trade[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(10);
  const [market, setMarket] = useState<"all" | "spot" | "usdt_m">("all");

  useEffect(() => {
    setPage(1);
  }, [pageSize, market]);

  useEffect(() => {
    const offset = (page - 1) * pageSize;
    const q =
      market === "all"
        ? `/api/trades?limit=${pageSize}&offset=${offset}`
        : `/api/trades?limit=${pageSize}&offset=${offset}&market=${market}`;
    apiFetch<Paginated<Trade>>(q).then((res) => {
      setTrades(res.items);
      setTotal(res.total);
    });
  }, [page, pageSize, market]);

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
          <p className="mt-1 text-sm text-bn-muted">共 {total} 条</p>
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
        <div className="touch-scroll-x">
          <table className="table-mobile w-full text-sm md:min-w-0">
            <thead>
              <tr className="border-b border-bn-border text-left text-bn-muted">
                <th className="px-4 py-3 font-medium">时间</th>
                <th className="px-4 py-3 font-medium">告警单号</th>
                <th className="px-4 py-3 font-medium">流水单号</th>
                <th className="px-4 py-3 font-medium">币种</th>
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
                  <td className="px-4 py-3 text-xs text-bn-muted">
                    {(t.market || "spot") === "usdt_m" ? "USDT-M" : "SPOT"}
                  </td>
                  <td
                    className={`px-4 py-3 font-mono ${
                      t.side.includes("short") || t.side === "sell"
                        ? "text-bn-red"
                        : "text-bn-green"
                    }`}
                  >
                    {sideLabel(t.side)}
                  </td>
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
