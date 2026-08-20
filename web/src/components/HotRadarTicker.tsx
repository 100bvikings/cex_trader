"use client";

import Link from "next/link";
import { displaySymbol } from "@/lib/format";

export type HotRadarItem = {
  symbol: string;
  change_24h_pct: number;
  rank?: number;
};

function fmtPct(v: number) {
  const sign = v >= 0 ? "+" : "";
  return `${sign}${v.toFixed(2)}%`;
}

function TickerItem({ item }: { item: HotRadarItem }) {
  const up = item.change_24h_pct >= 0;
  return (
    <Link
      href={`/symbol/${item.symbol}`}
      className="inline-flex shrink-0 items-center gap-1.5 font-mono text-sm hover:text-bn-yellow"
    >
      {item.rank != null && (
        <span className="min-w-[1.25rem] text-xs text-bn-muted">{item.rank}</span>
      )}
      <span className="font-medium">{displaySymbol(item.symbol)}</span>
      <span className={up ? "text-bn-green" : "text-bn-red"}>({fmtPct(item.change_24h_pct)})</span>
    </Link>
  );
}

export default function HotRadarTicker({ items }: { items: HotRadarItem[] }) {
  if (!items.length) {
    return (
      <div className="card flex h-10 items-center justify-center text-sm text-bn-muted">
        扫描中…
      </div>
    );
  }

  const loop = [...items, ...items];

  return (
    <div className="hot-radar-ticker card flex h-10 items-center overflow-hidden">
      <div className="shrink-0 border-r border-bn-border px-3 text-xs font-medium text-bn-muted">
        24h
      </div>
      <div className="relative min-w-0 flex-1 overflow-hidden">
        <div className="hot-radar-track flex w-max items-center gap-10 px-6">
          {loop.map((item, i) => (
            <TickerItem key={`${item.symbol}-${i}`} item={item} />
          ))}
        </div>
      </div>
    </div>
  );
}
