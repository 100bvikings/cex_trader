"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import ListPagination, { PageSize } from "@/components/ListPagination";
import PnlPieChart from "@/components/PnlPieChart";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import {
  alertAnchor,
  displaySymbol,
  fmtDateLabel,
  fmtPct,
  fmtPrice,
  fmtTime,
  fmtUsd,
  levelClass,
} from "@/lib/format";

type ReportSummary = {
  report_date: string;
  total_pnl_usdt: number;
  closed_count: number;
  win_count: number;
  loss_count: number;
  avg_pnl_pct: number | null;
  avg_hold_hours: number | null;
  generated_at: string | null;
  live: boolean;
};

type ReportItem = {
  symbol: string;
  buy_price: number;
  sell_price: number;
  buy_amount_usdt: number;
  sell_amount_usdt: number;
  buy_time: string;
  sell_time: string;
  buy_alert_type: string | null;
  sell_alert_type: string | null;
  buy_alert_level: string | null;
  sell_alert_level: string | null;
  buy_alert_no: string | null;
  sell_alert_no: string | null;
  pnl_usdt: number;
  pnl_pct: number;
  hold_hours: number;
  fee_usdt: number;
  peak_price: number | null;
};

type DailyReport = {
  date: string;
  live: boolean;
  summary: ReportSummary;
  items: ReportItem[];
  total: number;
  pie: { symbol: string; pnl_usdt: number }[];
};

type DateOption = {
  report_date: string;
  total_pnl_usdt: number;
  closed_count: number;
  live?: boolean;
};

function todayKey() {
  return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Shanghai" });
}

function ReportMobileCard({ row }: { row: ReportItem }) {
  return (
    <article className="rounded-lg border border-bn-border/80 bg-bn-bg/40 p-3">
      <div className="flex items-start justify-between gap-3">
        <Link href={`/symbol/${row.symbol}`} className="font-mono font-semibold hover:text-bn-yellow">
          {displaySymbol(row.symbol)}
        </Link>
        <div className="shrink-0 text-right">
          <div className={`font-mono text-sm ${row.pnl_usdt >= 0 ? "text-bn-green" : "text-bn-red"}`}>
            {fmtUsd(row.pnl_usdt)}
          </div>
          <div className={`font-mono text-xs ${row.pnl_pct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
            {fmtPct(row.pnl_pct)}
          </div>
        </div>
      </div>
      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-bn-muted">
        <div>
          买 <span className="font-mono text-bn-text">{fmtPrice(row.buy_price)}</span>
        </div>
        <div>
          卖 <span className="font-mono text-bn-text">{fmtPrice(row.sell_price)}</span>
        </div>
        <div>
          买入额 <span className="font-mono text-bn-text">{fmtUsd(row.buy_amount_usdt)}</span>
        </div>
        <div>
          持仓 <span className="font-mono text-bn-text">{row.hold_hours}h</span>
        </div>
        <div className="col-span-2 font-mono">{fmtTime(row.buy_time)} → {fmtTime(row.sell_time)}</div>
        <div className="col-span-2">
          告警{" "}
          {row.buy_alert_no ? (
            <Link
              href={`/alerts#${alertAnchor(row.buy_alert_no)}`}
              className="font-mono text-bn-yellow hover:underline"
            >
              <span className={row.buy_alert_level ? levelClass(row.buy_alert_level) : ""}>
                {row.buy_alert_level ?? "—"}
              </span>{" "}
              {row.buy_alert_type ?? ""}
            </Link>
          ) : (
            "—"
          )}
          {" / "}
          {row.sell_alert_no ? (
            <Link
              href={`/alerts#${alertAnchor(row.sell_alert_no)}`}
              className="font-mono text-bn-yellow hover:underline"
            >
              <span className={row.sell_alert_level ? levelClass(row.sell_alert_level) : ""}>
                {row.sell_alert_level ?? "—"}
              </span>{" "}
              {row.sell_alert_type ?? ""}
            </Link>
          ) : (
            "—"
          )}
        </div>
      </div>
    </article>
  );
}

export default function ReportsPage() {
  const { venueQuery } = useVenue();
  const venueTitle = useVenueTitle();
  const [dates, setDates] = useState<DateOption[]>([]);
  const [selectedDate, setSelectedDate] = useState(todayKey());
  const [report, setReport] = useState<DailyReport | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(10);

  const loadDates = useCallback(() => {
    apiFetch<{ items: DateOption[] }>(
      `/api/reports/dates?limit=60&venue=${encodeURIComponent(venueQuery)}`,
    ).then((res) => {
      setDates(res.items);
      if (res.items.length && !res.items.some((d) => d.report_date === selectedDate)) {
        setSelectedDate(res.items[0].report_date);
      }
    });
  }, [selectedDate, venueQuery]);

  useEffect(() => {
    loadDates();
  }, [loadDates]);

  useEffect(() => {
    setPage(1);
  }, [selectedDate, pageSize, venueQuery]);

  useEffect(() => {
    const offset = (page - 1) * pageSize;
    apiFetch<DailyReport>(
      `/api/reports/daily?date=${encodeURIComponent(selectedDate)}&limit=${pageSize}&offset=${offset}&venue=${encodeURIComponent(venueQuery)}`,
    ).then(setReport);
  }, [selectedDate, page, pageSize, venueQuery]);

  const summary = report?.summary;
  const items = report?.items ?? [];
  const pie = report?.pie ?? [];
  const total = report?.total ?? 0;

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end sm:justify-between sm:gap-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold sm:text-2xl">盈亏报表</h1>
          <p className="mt-1 text-sm text-bn-muted">
            {venueTitle} · 按北京时间自然日汇总已平仓 round-trip
            {summary?.live
              ? " · 当日实时计算"
              : summary?.generated_at
                ? ` · 生成于 ${fmtTime(summary.generated_at)}`
                : ""}
          </p>
        </div>
        <div className="flex w-full flex-col gap-1 sm:w-auto sm:flex-row sm:items-center sm:gap-2">
          <label htmlFor="report-date" className="text-sm text-bn-muted">
            报表日期
          </label>
          <select
            id="report-date"
            className="min-h-11 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 text-base sm:min-h-0 sm:w-auto sm:min-w-[16rem] sm:text-sm"
            value={selectedDate}
            onChange={(e) => setSelectedDate(e.target.value)}
          >
            {!dates.some((d) => d.report_date === todayKey()) && (
              <option value={todayKey()}>{fmtDateLabel(todayKey())}（今日）</option>
            )}
            {dates.map((d) => (
              <option key={d.report_date} value={d.report_date}>
                {fmtDateLabel(d.report_date)}
                {d.live ? "（实时）" : ""} · {d.closed_count} 笔 · {fmtUsd(d.total_pnl_usdt)} U
              </option>
            ))}
          </select>
        </div>
      </div>

      {summary && (
        <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-5">
          <div className="card p-3 sm:p-4 col-span-2 sm:col-span-1 lg:col-span-1">
            <div className="text-xs text-bn-muted">当日盈亏</div>
            <div
              className={`mt-1 font-mono text-lg font-semibold sm:text-xl ${
                summary.total_pnl_usdt >= 0 ? "text-bn-green" : "text-bn-red"
              }`}
            >
              {fmtUsd(summary.total_pnl_usdt)} USDT
            </div>
          </div>
          <div className="card p-3 sm:p-4">
            <div className="text-xs text-bn-muted">平仓笔数</div>
            <div className="mt-1 font-mono text-lg font-semibold sm:text-xl">{summary.closed_count}</div>
          </div>
          <div className="card p-3 sm:p-4">
            <div className="text-xs text-bn-muted">盈 / 亏</div>
            <div className="mt-1 font-mono text-lg font-semibold sm:text-xl">
              <span className="text-bn-green">{summary.win_count}</span>
              <span className="text-bn-muted"> / </span>
              <span className="text-bn-red">{summary.loss_count}</span>
            </div>
          </div>
          <div className="card p-3 sm:p-4">
            <div className="text-xs text-bn-muted">平均收益率</div>
            <div className="mt-1 font-mono text-lg font-semibold sm:text-xl">
              {summary.avg_pnl_pct != null ? fmtPct(summary.avg_pnl_pct) : "—"}
            </div>
          </div>
          <div className="card p-3 sm:p-4">
            <div className="text-xs text-bn-muted">平均持仓</div>
            <div className="mt-1 font-mono text-lg font-semibold sm:text-xl">
              {summary.avg_hold_hours != null ? `${summary.avg_hold_hours} h` : "—"}
            </div>
          </div>
        </div>
      )}

      <PnlPieChart data={pie} />

      <div className="card overflow-hidden">
        <div className="border-b border-bn-border px-4 py-3 text-sm text-bn-muted">
          {fmtDateLabel(selectedDate)} 明细 · 共 {total} 笔
        </div>

        <div className="space-y-2 p-3 md:hidden">
          {items.map((row) => (
            <ReportMobileCard key={`${row.symbol}-${row.sell_time}-${row.buy_time}`} row={row} />
          ))}
          {!items.length && <div className="py-12 text-center text-bn-muted">该日暂无平仓记录</div>}
        </div>

        <div className="hidden touch-scroll-x md:block">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-bn-border text-left text-bn-muted">
                <th className="px-4 py-3 font-medium">币种</th>
                <th className="px-4 py-3 font-medium">买入价</th>
                <th className="px-4 py-3 font-medium">卖出价</th>
                <th className="px-4 py-3 font-medium">买入金额</th>
                <th className="px-4 py-3 font-medium">卖出金额</th>
                <th className="px-4 py-3 font-medium">买入时间</th>
                <th className="px-4 py-3 font-medium">卖出时间</th>
                <th className="px-4 py-3 font-medium">买入告警</th>
                <th className="px-4 py-3 font-medium">卖出告警</th>
                <th className="px-4 py-3 font-medium">盈亏</th>
                <th className="px-4 py-3 font-medium">收益率</th>
                <th className="px-4 py-3 font-medium">持仓</th>
                <th className="px-4 py-3 font-medium">手续费</th>
                <th className="px-4 py-3 font-medium">峰值价</th>
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr
                  key={`${row.symbol}-${row.sell_time}-${row.buy_time}`}
                  className="border-b border-bn-border/50 hover:bg-bn-bg/50"
                >
                  <td className="px-4 py-3">
                    <Link href={`/symbol/${row.symbol}`} className="font-mono hover:text-bn-yellow">
                      {displaySymbol(row.symbol)}
                    </Link>
                  </td>
                  <td className="px-4 py-3 font-mono">{fmtPrice(row.buy_price)}</td>
                  <td className="px-4 py-3 font-mono">{fmtPrice(row.sell_price)}</td>
                  <td className="px-4 py-3 font-mono">{fmtUsd(row.buy_amount_usdt)}</td>
                  <td className="px-4 py-3 font-mono">{fmtUsd(row.sell_amount_usdt)}</td>
                  <td className="px-4 py-3 font-mono text-xs text-bn-muted whitespace-nowrap">
                    {fmtTime(row.buy_time)}
                  </td>
                  <td className="px-4 py-3 font-mono text-xs text-bn-muted whitespace-nowrap">
                    {fmtTime(row.sell_time)}
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap">
                    {row.buy_alert_no ? (
                      <Link
                        href={`/alerts#${alertAnchor(row.buy_alert_no)}`}
                        className="font-mono text-xs text-bn-yellow hover:underline"
                        title={row.buy_alert_type ?? undefined}
                      >
                        <span className={row.buy_alert_level ? levelClass(row.buy_alert_level) : ""}>
                          {row.buy_alert_level ?? "—"}
                        </span>{" "}
                        {row.buy_alert_type ?? ""}
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap">
                    {row.sell_alert_no ? (
                      <Link
                        href={`/alerts#${alertAnchor(row.sell_alert_no)}`}
                        className="font-mono text-xs text-bn-yellow hover:underline"
                        title={row.sell_alert_type ?? undefined}
                      >
                        <span className={row.sell_alert_level ? levelClass(row.sell_alert_level) : ""}>
                          {row.sell_alert_level ?? "—"}
                        </span>{" "}
                        {row.sell_alert_type ?? ""}
                      </Link>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className={`px-4 py-3 font-mono ${row.pnl_usdt >= 0 ? "text-bn-green" : "text-bn-red"}`}>
                    {fmtUsd(row.pnl_usdt)}
                  </td>
                  <td className={`px-4 py-3 font-mono ${row.pnl_pct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
                    {fmtPct(row.pnl_pct)}
                  </td>
                  <td className="px-4 py-3 font-mono text-bn-muted">{row.hold_hours}h</td>
                  <td className="px-4 py-3 font-mono text-bn-muted">
                    {row.fee_usdt > 0 ? fmtUsd(row.fee_usdt) : "—"}
                  </td>
                  <td className="px-4 py-3 font-mono text-bn-muted">
                    {row.peak_price != null ? fmtPrice(row.peak_price) : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!items.length && <div className="py-12 text-center text-bn-muted">该日暂无平仓记录</div>}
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
