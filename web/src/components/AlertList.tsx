"use client";

import Link from "next/link";
import { AlertItem } from "@/components/AlertCard";
import { ScoreHoverTrigger } from "@/components/AlertScoreBreakdown";
import { alertAnchor, displaySymbol, fmtTime, levelClass, orderAnchor } from "@/lib/format";

function alertRowClass(alert: AlertItem) {
  const orderNo = alert.trade_order_no;
  if (!orderNo) return "hover:bg-bn-bg/50";
  if (orderNo.startsWith("BUY")) return "bg-bn-green/10 hover:bg-bn-green/15";
  if (orderNo.startsWith("SELL")) return "bg-bn-red/10 hover:bg-bn-red/15";
  return "hover:bg-bn-bg/50";
}

export default function AlertList({ alerts }: { alerts: AlertItem[] }) {
  if (!alerts.length) {
    return <div className="py-16 text-center text-sm text-bn-muted">暂无告警</div>;
  }

  return (
    <div className="touch-scroll-x">
      <table className="table-mobile w-full text-sm md:min-w-0">
        <thead>
          <tr className="border-b border-bn-border text-left text-xs text-bn-muted">
            <th className="px-4 py-3 font-medium">时间</th>
            <th className="px-4 py-3 font-medium">单号</th>
            <th className="px-4 py-3 font-medium">等级</th>
            <th className="px-4 py-3 font-medium">币种</th>
            <th className="px-4 py-3 font-medium">市场</th>
            <th className="px-4 py-3 font-medium">类型</th>
            <th className="px-4 py-3 font-medium">分数</th>
            <th className="px-4 py-3 font-medium">价格</th>
            <th className="px-4 py-3 font-medium">成交</th>
          </tr>
        </thead>
        <tbody>
          {alerts.map((a) => (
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
              <td className="px-4 py-2.5">
                <Link href={`/symbol/${a.symbol}`} className="font-mono hover:text-bn-yellow">
                  {displaySymbol(a.symbol)}
                </Link>
              </td>
              <td className="px-4 py-2.5 text-xs text-bn-muted">{a.market}</td>
              <td className="px-4 py-2.5 font-mono text-xs">{a.alert_type}</td>
              <td className="px-4 py-2.5 font-mono text-bn-yellow">
                <ScoreHoverTrigger alert={a}>
                  {a.score?.toFixed(0) ?? "—"}
                </ScoreHoverTrigger>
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
          ))}
        </tbody>
      </table>
    </div>
  );
}
