"use client";

import Link from "next/link";
import { ReactNode } from "react";
import { AlertItem } from "@/components/AlertCard";
import SignalSourceBadge from "@/components/SignalSourceBadge";
import TradePnl from "@/components/TradePnl";
import { alertDirectionOf, directionClass } from "@/lib/alertDirection";
import { displaySymbol, fmtShortTime, fmtUsd, levelClass } from "@/lib/format";

const VISIBLE_ROWS = 10;
/** 单行 2.25rem + gap 0.375rem，严格只露出 10 行 */
const VIEWPORT_HEIGHT = `calc(2.25rem * ${VISIBLE_ROWS} + 0.375rem * ${VISIBLE_ROWS - 1})`;

const alertRowGrid =
  "grid h-9 shrink-0 grid-cols-[2rem_1.75rem_minmax(0,1fr)_3.25rem_2.25rem_3.25rem] items-center gap-1 px-1.5 sm:grid-cols-[2.5rem_2rem_minmax(0,1fr)_4rem_2.5rem_4.5rem] sm:gap-2 sm:px-2";
const tradeRowGrid =
  "grid h-9 shrink-0 grid-cols-[1.5rem_minmax(0,1fr)_3.5rem_4rem] items-center gap-1.5 px-1 sm:px-1.5 lg:grid-cols-[1.5rem_minmax(0,1fr)_3rem_3.75rem] lg:gap-1 lg:px-0 xl:grid-cols-[1.5rem_minmax(0,1fr)_3.5rem_4rem] xl:gap-1.5 xl:px-1.5";

function PreviewHeader({ columns, className }: { columns: string[]; className: string }) {
  return (
    <div
      className={`${className} border-b border-bn-border/60 pb-1.5 text-xs text-bn-muted`}
    >
      {columns.map((col) => (
        <span key={col} className={col === "币种" ? "truncate" : col === "盈亏(U)" ? "text-right" : ""}>
          {col}
        </span>
      ))}
    </div>
  );
}

function VerticalMarquee<T>({
  items,
  emptyText,
  header,
  renderItem,
}: {
  items: T[];
  emptyText: string;
  header?: ReactNode;
  renderItem: (item: T, key: string) => ReactNode;
}) {
  const viewport = (
    <div
      className="dashboard-vscroll-viewport overflow-hidden"
      style={{ height: VIEWPORT_HEIGHT }}
    >
      {items.length === 0 ? (
        <div className="flex h-full items-center justify-center text-xs text-bn-muted">{emptyText}</div>
      ) : items.length > VISIBLE_ROWS ? (
        <div
          className="dashboard-vscroll-track flex flex-col gap-1.5"
          style={{ animationDuration: `${Math.max(30, items.length * 3)}s` }}
        >
          {[
            ...items.map((item, i) => renderItem(item, `a-${i}`)),
            ...items.map((item, i) => renderItem(item, `b-${i}`)),
          ]}
        </div>
      ) : (
        <div className="flex h-full flex-col gap-1.5 overflow-hidden">
          {items.map((item, i) => renderItem(item, `s-${i}`))}
        </div>
      )}
    </div>
  );

  return (
    <div className="mt-3 flex min-h-0 flex-1 flex-col border-t border-bn-border pt-3">
      {header}
      {viewport}
      <div className="min-h-0 flex-1" aria-hidden />
    </div>
  );
}

const rowLinkClass = "rounded text-sm transition hover:bg-bn-bg";

export function AlertPreviewCard({
  alertsToday,
  totalAlerts,
  alerts,
}: {
  alertsToday: number;
  totalAlerts: number;
  alerts: AlertItem[];
}) {
  return (
    <div className="card flex h-full min-h-0 flex-col p-4">
      <Link href="/alerts" className="group block shrink-0">
        <div className="text-xs uppercase tracking-wide text-bn-muted">告警记录</div>
        <div className="mt-1 flex items-end justify-between gap-2">
          <span className="font-mono text-2xl font-semibold text-bn-text">
            {alertsToday || totalAlerts}
          </span>
          <span className="text-xs text-bn-yellow group-hover:underline">全部告警 →</span>
        </div>
        <div className="mt-0.5 text-xs text-bn-muted">
          今日（北京时间）· 新→旧
          {alerts.length > VISIBLE_ROWS ? ` · 屏显 ${VISIBLE_ROWS} 条滚动` : ""}
        </div>
      </Link>
      <VerticalMarquee
        items={alerts}
        emptyText="暂无告警"
        header={
          <PreviewHeader
            className={alertRowGrid}
            columns={["等级", "方向", "币种", "信号源", "分数", "时间"]}
          />
        }
        renderItem={(a, key) => {
          const { label: dirLabel, direction } = alertDirectionOf(a);
          return (
          <Link key={key} href={`/symbol/${a.symbol}`} className={`${rowLinkClass} ${alertRowGrid}`}>
            <span className={`font-mono font-bold ${levelClass(a.alert_level)}`}>{a.alert_level}</span>
            <span className={`font-mono text-xs font-bold ${directionClass(direction)}`}>{dirLabel}</span>
            <span className="truncate font-mono font-medium">{displaySymbol(a.symbol)}</span>
            <SignalSourceBadge source={a.signal_source} alertType={a.alert_type} compact />
            <span className="font-mono text-bn-yellow">{a.score?.toFixed(0) ?? "—"}</span>
            <span className="text-right font-mono text-xs text-bn-muted">{fmtShortTime(a.signal_time)}</span>
          </Link>
          );
        }}
      />
    </div>
  );
}

export type TradePreview = {
  id: number;
  order_no?: string | null;
  symbol: string;
  side: string;
  cost_usdt: number;
  pnl_usdt?: number | null;
  pnl_pct?: number | null;
  signal_time: string;
};

function tradeHref(t: TradePreview) {
  if (t.order_no) {
    return `/trades#order-${encodeURIComponent(t.order_no)}`;
  }
  return "/trades";
}

export function TradePreviewCard({ trades }: { trades: TradePreview[] }) {
  const buys = trades.filter((t) => t.side === "buy").length;
  const sells = trades.filter((t) => t.side === "sell").length;

  return (
    <div className="card flex h-full min-h-0 flex-col p-4">
      <Link href="/trades" className="group block shrink-0">
        <div className="text-xs uppercase tracking-wide text-bn-muted">交易记录</div>
        <div className="mt-1 flex items-end justify-between gap-2">
          <span className="font-mono text-2xl font-semibold text-bn-text">{trades.length}</span>
          <span className="text-xs text-bn-yellow group-hover:underline">全部交易 →</span>
        </div>
        <div className="mt-0.5 text-xs text-bn-muted">
          买 {buys} · 卖 {sells}
          {trades.length > VISIBLE_ROWS ? ` · 屏显 ${VISIBLE_ROWS} 条滚动` : ""}
        </div>
      </Link>
      <VerticalMarquee
        items={trades}
        emptyText="暂无交易"
        header={<PreviewHeader className={tradeRowGrid} columns={["方向", "币种", "金额", "盈亏(U)"]} />}
        renderItem={(t, key) => (
          <Link key={key} href={tradeHref(t)} className={`${rowLinkClass} ${tradeRowGrid}`}>
            <span
              className={`font-mono text-xs font-bold ${
                t.side === "buy" ? "text-bn-green" : "text-bn-red"
              }`}
            >
              {t.side === "buy" ? "买" : "卖"}
            </span>
            <span className="min-w-0 font-mono leading-tight">
              <span className="block truncate font-medium lg:text-xs xl:text-sm" title={displaySymbol(t.symbol)}>
                {displaySymbol(t.symbol)}
              </span>
              <span className="block truncate text-[10px] text-bn-muted">#{t.id}</span>
            </span>
            <span className="whitespace-nowrap font-mono text-[11px] lg:text-[10px] xl:text-[11px]">{fmtUsd(t.cost_usdt)}</span>
            {t.pnl_usdt != null || t.pnl_pct != null ? (
              <TradePnl amount={t.pnl_usdt} pct={t.pnl_pct} variant="compact" />
            ) : (
              <span className="text-right font-mono text-[11px] leading-tight text-bn-muted">
                {fmtShortTime(t.signal_time)}
              </span>
            )}
          </Link>
        )}
      />
    </div>
  );
}
