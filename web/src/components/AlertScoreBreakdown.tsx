"use client";

import Link from "next/link";
import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { AlertItem } from "@/components/AlertCard";

const DIM_LABELS: Record<string, string> = {
  momentum: "动量",
  volume_price: "量价",
  technical: "技术",
  chip_leverage: "筹码",
  catalyst: "催化剂",
  flow: "资金",
  penalties: "扣分",
  total: "总分",
};

const DIMS = ["momentum", "volume_price", "technical", "chip_leverage", "catalyst", "flow"] as const;

export function AlertScoreBreakdownPanel({ alert }: { alert: AlertItem }) {
  const bd = alert.score_breakdown ?? {};
  const details = (bd.details ?? {}) as Record<string, unknown>;
  const isHardSell =
    alert.alert_type.startsWith("SELL_") && alert.alert_type !== "SELL_SOFT";

  if (!alert.score_breakdown && alert.score == null) {
    return <p className="text-bn-muted">无评分明细</p>;
  }

  if (isHardSell) {
    return (
      <div className="space-y-1.5 text-bn-muted">
        <p className="text-bn-text">硬规则卖出，不适用买入六维评分（总分 100 仅表示 A 级强制平仓）。</p>
        {alert.message && <p className="text-xs">{alert.message}</p>}
        {details.sell_rule != null && (
          <p>
            触发规则 <span className="font-mono text-bn-yellow">{String(details.sell_rule)}</span>
          </p>
        )}
        {details.pnl_pct != null && (
          <p>
            持仓盈亏{" "}
            <span
              className={`font-mono ${Number(details.pnl_pct) >= 0 ? "text-bn-green" : "text-bn-red"}`}
            >
              {Number(details.pnl_pct) >= 0 ? "+" : ""}
              {Number(details.pnl_pct).toFixed(1)}%
            </span>
          </p>
        )}
        {details.entry_price != null && (
          <p>
            买入价 <span className="font-mono">${Number(details.entry_price).toPrecision(4)}</span>
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-x-3 gap-y-1">
        {DIMS.map((k) => (
          <div key={k} className="flex justify-between gap-2">
            <span className="text-bn-muted">{DIM_LABELS[k]}</span>
            <span className="font-mono text-bn-text">
              {typeof bd[k] === "number" ? (bd[k] as number).toFixed(1) : "—"}
            </span>
          </div>
        ))}
        {typeof bd.penalties === "number" && bd.penalties !== 0 && (
          <div className="flex justify-between gap-2">
            <span className="text-bn-muted">扣分</span>
            <span className="font-mono text-bn-red">{bd.penalties.toFixed(1)}</span>
          </div>
        )}
        <div className="col-span-2 flex justify-between gap-2 border-t border-bn-border pt-1.5">
          <span className="text-bn-muted">总分</span>
          <span className="font-mono font-semibold text-bn-yellow">
            {typeof bd.total === "number" ? bd.total.toFixed(1) : alert.score?.toFixed(1) ?? "—"}
          </span>
        </div>
      </div>
      {(details.rsi != null || details.patterns || details.macd_cross != null) && (
        <div className="border-t border-bn-border pt-2 text-bn-muted">
          {details.rsi != null && <span className="mr-3">RSI {Number(details.rsi).toFixed(1)}</span>}
          {details.macd_cross != null && (
            <span className="mr-3">MACD {details.macd_cross ? "金叉" : "—"}</span>
          )}
          {Array.isArray(details.patterns) && details.patterns.length > 0 && (
            <span>形态 {(details.patterns as string[]).join(", ")}</span>
          )}
        </div>
      )}
      <Link href="/strategy" className="inline-block text-bn-yellow hover:underline">
        查看完整计算公式 →
      </Link>
    </div>
  );
}

export function ScoreHoverTrigger({
  alert,
  children,
}: {
  alert: AlertItem;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0, above: true });
  const anchorRef = useRef<HTMLSpanElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const updatePos = () => {
    const rect = anchorRef.current?.getBoundingClientRect();
    if (!rect) return;

    const panelW = 280;
    const gap = 6;
    const panelH = panelRef.current?.offsetHeight ?? 200;
    let left = rect.left;
    if (left + panelW > window.innerWidth - 8) {
      left = window.innerWidth - panelW - 8;
    }

    const fitsAbove = rect.top - panelH - gap >= 8;
    setPos({
      top: fitsAbove ? rect.top - gap : rect.bottom + gap,
      left: Math.max(8, left),
      above: fitsAbove,
    });
  };

  const show = () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
    setOpen(true);
  };

  useLayoutEffect(() => {
    if (open) updatePos();
  }, [open, alert.id]);

  const hide = () => {
    closeTimer.current = setTimeout(() => setOpen(false), 120);
  };

  const keep = () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
  };

  return (
    <>
      <span
        ref={anchorRef}
        className="inline-block"
        onMouseEnter={show}
        onMouseLeave={hide}
        onFocus={show}
        onBlur={hide}
        tabIndex={0}
      >
        {children}
      </span>
      {open && (
        <div
          ref={panelRef}
          className="fixed z-[200] w-[280px] rounded-lg border border-bn-border bg-bn-panel p-3 text-xs shadow-xl"
          style={{
            top: pos.top,
            left: pos.left,
            transform: pos.above ? "translateY(-100%)" : undefined,
          }}
          onMouseEnter={keep}
          onMouseLeave={hide}
        >
          <div className="mb-2 font-medium text-bn-text">评分明细</div>
          <AlertScoreBreakdownPanel alert={alert} />
        </div>
      )}
    </>
  );
}
