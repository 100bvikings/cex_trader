"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { fmtUsd } from "@/lib/format";
import { useVenue } from "@/context/VenueContext";
import {
  VenueAccount,
  VenuesBalancesResponse,
  venueLabel,
} from "@/lib/venues";

/** 各所权益卡片 — 数据驱动，新增交易所自动出现。 */
export default function VenuesOverview() {
  const { venue, venueQuery, isAll, setVenue } = useVenue();
  const [items, setItems] = useState<VenueAccount[]>([]);
  const [aggregate, setAggregate] = useState<VenuesBalancesResponse["aggregate"] | null>(
    null,
  );
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      apiFetch<VenuesBalancesResponse>(`/api/venues/balances?venue=${encodeURIComponent(venueQuery)}`)
        .then((res) => {
          if (cancelled) return;
          setItems(res.items || []);
          setAggregate(res.aggregate || null);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    };
    setLoading(true);
    load();
    const t = setInterval(load, 20_000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, [venueQuery]);

  if (loading && items.length === 0) {
    return (
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <div key={i} className="card h-24 animate-pulse bg-bn-panel/50" />
        ))}
      </div>
    );
  }

  if (items.length === 0) return null;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-sm font-medium text-bn-text">交易所账户</h2>
          <p className="text-xs text-bn-muted">
            {isAll
              ? aggregate
                ? `合计权益 ${fmtUsd(aggregate.equity_usdt)} · ${aggregate.connected}/${aggregate.venues} 已连接`
                : "多所汇总"
              : "当前所选交易所"}
          </p>
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {items.map((v) => {
          const active = !isAll && venue === v.id;
          return (
            <button
              key={v.id}
              type="button"
              onClick={() => setVenue(active ? "all" : v.id)}
              className={`card p-3 text-left transition hover:ring-1 hover:ring-bn-yellow/40 ${
                active ? "ring-1 ring-bn-yellow/50" : ""
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-bn-yellow">{venueLabel(v)}</span>
                <span
                  className={`rounded px-1.5 py-0.5 text-[10px] ${
                    v.connected
                      ? "bg-bn-green/15 text-bn-green"
                      : "bg-bn-red/15 text-bn-red"
                  }`}
                >
                  {v.connected ? (v.demo ? "Demo" : "Live") : "离线"}
                </span>
              </div>
              <div className="mt-2 font-mono text-lg text-bn-text">
                {v.connected && v.equity_usdt != null ? fmtUsd(v.equity_usdt) : "—"}
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-bn-muted">
                {v.spot_usdt != null && <span>现金 {fmtUsd(v.spot_usdt)}</span>}
                {v.connected &&
                  v.equity_usdt != null &&
                  v.spot_usdt != null &&
                  v.equity_usdt - v.spot_usdt >= 1 && (
                    <span>持仓 {fmtUsd(v.equity_usdt - v.spot_usdt)}</span>
                  )}
                {v.futures_usdt != null && v.futures_usdt > 0 && (
                  <span>合约 {fmtUsd(v.futures_usdt)}</span>
                )}
                {!v.connected && v.error && (
                  <span className="text-bn-red/80 truncate max-w-full">{v.error}</span>
                )}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
