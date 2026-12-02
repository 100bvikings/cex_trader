"use client";

import { useVenue } from "@/context/VenueContext";
import { VENUE_ALL, venueLabel } from "@/lib/venues";

/** 顶栏交易所切换 — 选项来自 /api/venues，新增所无需改前端硬编码。 */
export default function VenueSelector({ compact = false }: { compact?: boolean }) {
  const { venue, setVenue, venues, loading } = useVenue();

  if (loading && venues.length === 0) {
    return (
      <span className="rounded px-2 py-1 text-[10px] text-bn-muted sm:text-xs">交易所…</span>
    );
  }

  if (venues.length === 0) return null;

  return (
    <label className={`inline-flex items-center gap-1.5 ${compact ? "" : ""}`}>
      {!compact && (
        <span className="hidden text-[10px] uppercase tracking-wide text-bn-muted sm:inline">
          交易所
        </span>
      )}
      <select
        value={venue}
        onChange={(e) => setVenue(e.target.value)}
        className="max-w-[9.5rem] rounded border border-bn-border bg-bn-panel px-2 py-1 text-xs text-bn-text outline-none focus:border-bn-yellow sm:max-w-[11rem] sm:text-sm"
        aria-label="选择交易所"
      >
        <option value={VENUE_ALL}>全部</option>
        {venues.map((v) => (
          <option key={v.id} value={v.id}>
            {venueLabel(v)}
            {v.demo ? " · Demo" : ""}
            {!v.trading_ready ? " · 未配密钥" : ""}
          </option>
        ))}
      </select>
    </label>
  );
}
