"use client";

import { levelBg, levelClass, fmtTime, displaySymbol } from "@/lib/format";
import { alertDirectionOf, directionClass } from "@/lib/alertDirection";
import Link from "next/link";
import { useState } from "react";
import { AlertScoreBreakdownPanel } from "@/components/AlertScoreBreakdown";
import SignalSourceBadge from "@/components/SignalSourceBadge";

export type AlertItem = {
  id?: number;
  alert_no?: string | null;
  symbol: string;
  market: string;
  alert_type: string;
  alert_level: string;
  score: number;
  price: number;
  signal_time: string;
  message?: string;
  score_breakdown?: Record<string, number | string | object>;
  trade_order_no?: string | null;
  exchange?: string;
  venues_seen?: string[];
  signal_source?: string | null;
  signal_source_label?: string | null;
  /** LONG / SHORT / EXIT_LONG / EXIT_SHORT — 建议交易方向 */
  direction?: string | null;
  direction_label?: string | null;
};

export default function AlertCard({
  alert,
  selected,
  onFocus,
}: {
  alert: AlertItem;
  selected?: boolean;
  onFocus?: (alert: AlertItem) => void;
}) {
  const [open, setOpen] = useState(false);
  const { label: dirLabel, direction } = alertDirectionOf(alert);

  const header = (
    <div className="flex items-start justify-between gap-3">
      <div>
        <div className="flex items-center gap-2">
          <span className={`font-mono text-lg font-bold ${levelClass(alert.alert_level)}`}>
            {alert.alert_level}
          </span>
          <span className={`font-mono text-sm font-bold ${directionClass(direction)}`}>{dirLabel}</span>
          <span className="font-mono font-semibold">{displaySymbol(alert.symbol)}</span>
          <SignalSourceBadge source={alert.signal_source} alertType={alert.alert_type} />
          {alert.exchange && (
            <span className="rounded bg-bn-yellow/10 px-1.5 py-0.5 text-xs text-bn-yellow">
              {alert.exchange}
            </span>
          )}
          <span className="rounded bg-bn-bg px-1.5 py-0.5 text-xs text-bn-muted">{alert.market}</span>
        </div>
        <div className="mt-1 text-sm text-bn-muted">
          {alert.alert_type}
          {alert.venues_seen && alert.venues_seen.length > 1
            ? ` · 聚合自 ${alert.venues_seen.join("/")}`
            : ""}
        </div>
        {alert.alert_no && (
          <div className="mt-1 font-mono text-xs text-bn-yellow">{alert.alert_no}</div>
        )}
        {alert.message && alert.alert_type.startsWith("SELL_") && (
          <div className="mt-1 text-xs text-bn-text">{alert.message}</div>
        )}
      </div>
      <div className="text-right">
        <div className="font-mono text-sm">${alert.price?.toPrecision(4) ?? "-"}</div>
        <div className="font-mono text-xs text-bn-yellow">总分 {alert.score?.toFixed(0)}</div>
      </div>
    </div>
  );

  return (
    <div
      className={`card border-l-4 p-4 transition ${levelBg(alert.alert_level)} ${
        selected ? "ring-2 ring-bn-yellow" : ""
      }`}
    >
      {onFocus ? (
        <button type="button" onClick={() => onFocus(alert)} className="block w-full text-left hover:opacity-90">
          {header}
          <div className="mt-1 text-xs text-bn-yellow">点击定位 K 线 →</div>
        </button>
      ) : (
        <Link href={`/symbol/${alert.symbol}`} className="block transition hover:opacity-90">
          {header}
        </Link>
      )}

      {alert.score_breakdown && (
        <div className="mt-3">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="text-xs text-bn-yellow hover:underline"
          >
            {open ? "收起评分明细" : "展开评分明细"}
          </button>
          {open && (
            <div className="mt-2 space-y-2 rounded border border-bn-border bg-bn-bg p-3 text-xs">
              <AlertScoreBreakdownPanel alert={alert} />
            </div>
          )}
        </div>
      )}

      {alert.trade_order_no && (
        <Link
          href={`/trades#order-${encodeURIComponent(alert.trade_order_no)}`}
          className="mt-2 inline-block font-mono text-xs text-bn-green hover:underline"
          onClick={(e) => e.stopPropagation()}
        >
          已成交 · {alert.trade_order_no}
        </Link>
      )}

      <div className="mt-2 text-xs text-bn-muted">{fmtTime(alert.signal_time)}</div>
    </div>
  );
}
