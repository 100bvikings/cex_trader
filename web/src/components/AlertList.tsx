"use client";

import Link from "next/link";
import { AlertItem } from "@/components/AlertCard";
import { ScoreHoverTrigger } from "@/components/AlertScoreBreakdown";
import SignalSourceBadge from "@/components/SignalSourceBadge";
import { alertDirectionOf, directionClass } from "@/lib/alertDirection";
import { alertAnchor, displaySymbol, fmtTime, levelClass, orderAnchor } from "@/lib/format";
import { inferSignalSource } from "@/lib/signalSources";

function alertRowClass(alert: AlertItem) {
  const src = alert.signal_source || inferSignalSource(alert.alert_type);
  if (src === "upbit_listing" || alert.alert_type === "UPBIT_LISTING") {
    return "bg-sky-500/10 hover:bg-sky-500/15";
  }
  const orderNo = alert.trade_order_no;
  if (!orderNo) return "hover:bg-bn-bg/50";
  if (orderNo.startsWith("BUY")) return "bg-bn-green/10 hover:bg-bn-green/15";
  if (orderNo.startsWith("SELL")) return "bg-bn-red/10 hover:bg-bn-red/15";
  return "hover:bg-bn-bg/50";
}

function AlertMobileCard({ a }: { a: AlertItem }) {
  const { label: dirLabel, direction } = alertDirectionOf(a);
  return (
    <article
      id={a.alert_no ? alertAnchor(a.alert_no) : undefined}
      className={`rounded-lg border border-bn-border/80 p-3 ${alertRowClass(a)}`}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`font-mono text-lg font-bold ${levelClass(a.alert_level)}`}>
              {a.alert_level}
            </span>
            <span className={`font-mono text-sm font-bold ${directionClass(direction)}`}>{dirLabel}</span>
            <Link href={`/symbol/${a.symbol}`} className="truncate font-mono font-semibold hover:text-bn-yellow">
              {displaySymbol(a.symbol)}
            </Link>
            <span className="rounded bg-bn-bg px-1.5 py-0.5 text-[10px] text-bn-muted">{a.market}</span>
            <SignalSourceBadge source={a.signal_source} alertType={a.alert_type} compact />
          </div>
          <div className="mt-1 font-mono text-xs text-bn-muted">{a.alert_type}</div>
          {a.alert_no && <div className="mt-1 truncate font-mono text-[11px] text-bn-yellow">{a.alert_no}</div>}
        </div>
        <div className="shrink-0 text-right">
          <div className="font-mono text-sm">${a.price?.toPrecision(4) ?? "—"}</div>
          <div className="font-mono text-xs text-bn-yellow">
            <ScoreHoverTrigger alert={a}>{a.score?.toFixed(0) ?? "—"}</ScoreHoverTrigger>
          </div>
        </div>
      </div>
      <div className="mt-2 flex items-center justify-between gap-2 text-xs text-bn-muted">
        <span className="font-mono">{fmtTime(a.signal_time)}</span>
        {a.trade_order_no ? (
          <Link
            href={`/trades#${orderAnchor(a.trade_order_no)}`}
            className="font-mono text-bn-green hover:underline"
          >
            查看成交
          </Link>
        ) : (
          <span>—</span>
        )}
      </div>
    </article>
  );
}

export default function AlertList({ alerts }: { alerts: AlertItem[] }) {
  if (!alerts.length) {
    return <div className="py-16 text-center text-sm text-bn-muted">暂无告警</div>;
  }

  return (
    <>
      <div className="space-y-2 p-3 md:hidden">
        {alerts.map((a) => (
          <AlertMobileCard key={a.id ?? a.signal_time} a={a} />
        ))}
      </div>

      <div className="hidden touch-scroll-x md:block">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-bn-border text-left text-xs text-bn-muted">
              <th className="px-4 py-3 font-medium">时间</th>
              <th className="px-4 py-3 font-medium">单号</th>
              <th className="px-4 py-3 font-medium">等级</th>
              <th className="px-4 py-3 font-medium">方向</th>
              <th className="px-4 py-3 font-medium">币种</th>
              <th className="px-4 py-3 font-medium">市场</th>
              <th className="px-4 py-3 font-medium">信号源</th>
              <th className="px-4 py-3 font-medium">类型</th>
              <th className="px-4 py-3 font-medium">分数</th>
              <th className="px-4 py-3 font-medium">价格</th>
              <th className="px-4 py-3 font-medium">成交</th>
            </tr>
          </thead>
          <tbody>
            {alerts.map((a) => {
              const { label: dirLabel, direction } = alertDirectionOf(a);
              return (
              <tr
                key={a.id ?? a.signal_time}
                id={a.alert_no ? alertAnchor(a.alert_no) : undefined}
                className={`border-b border-bn-border/50 transition ${alertRowClass(a)}`}
              >
                <td className="px-4 py-2.5 font-mono text-xs text-bn-muted whitespace-nowrap">
                  {fmtTime(a.signal_time)}
                </td>
                <td className="px-4 py-2.5 font-mono text-xs text-bn-yellow whitespace-nowrap">
                  {a.alert_no ?? "—"}
                </td>
                <td className={`px-4 py-2.5 font-mono font-bold ${levelClass(a.alert_level)}`}>
                  {a.alert_level}
                </td>
                <td className={`px-4 py-2.5 font-mono text-sm font-bold ${directionClass(direction)}`}>
                  {dirLabel}
                </td>
                <td className="px-4 py-2.5">
                  <Link href={`/symbol/${a.symbol}`} className="font-mono hover:text-bn-yellow">
                    {displaySymbol(a.symbol)}
                  </Link>
                </td>
                <td className="px-4 py-2.5 text-xs text-bn-muted">{a.market}</td>
                <td className="px-4 py-2.5">
                  <SignalSourceBadge source={a.signal_source} alertType={a.alert_type} compact />
                </td>
                <td className="px-4 py-2.5 font-mono text-xs">{a.alert_type}</td>
                <td className="px-4 py-2.5 font-mono text-bn-yellow">
                  <ScoreHoverTrigger alert={a}>{a.score?.toFixed(0) ?? "—"}</ScoreHoverTrigger>
                </td>
                <td className="px-4 py-2.5 font-mono">${a.price?.toPrecision(4) ?? "—"}</td>
                <td className="px-4 py-2.5">
                  {a.trade_order_no ? (
                    <Link
                      href={`/trades#${orderAnchor(a.trade_order_no)}`}
                      className="font-mono text-xs text-bn-green hover:underline"
                      title={a.trade_order_no}
                    >
                      查看
                    </Link>
                  ) : (
                    <span className="text-bn-muted">—</span>
                  )}
                </td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
