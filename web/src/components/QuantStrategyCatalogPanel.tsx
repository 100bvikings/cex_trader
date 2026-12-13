"use client";

import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";

type QuantItem = {
  id: string;
  name: string;
  status: string;
  status_label: string;
  enabled: boolean;
  category: string;
  category_label: string;
  market?: string;
  direction?: string;
  summary: string;
  impl_notes?: string;
  source: string;
  refs: string[];
};

type QuantCatalog = {
  hint?: string;
  items: QuantItem[];
  stats: {
    total: number;
    live: number;
    candidate: number;
    disabled: number;
    enabled?: number;
    binance?: number;
    system?: number;
  };
};

type FilterKey = "all" | "system" | "binance";

function statusClass(status: string) {
  if (status === "live") return "text-bn-green";
  if (status === "candidate") return "text-bn-yellow";
  return "text-bn-muted";
}

export function QuantStrategyCatalogPanel() {
  const [data, setData] = useState<QuantCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<FilterKey>("all");

  useEffect(() => {
    apiFetch<QuantCatalog>("/api/strategy/quant-strategies")
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : "加载失败"));
  }, []);

  const items = useMemo(() => {
    const all = data?.items ?? [];
    if (filter === "system") return all.filter((x) => x.source === "system");
    if (filter === "binance") return all.filter((x) => x.source === "binance");
    return all;
  }, [data, filter]);

  if (!data && !error) {
    return <div className="card py-16 text-center text-bn-muted">加载中…</div>;
  }

  return (
    <div className="space-y-4">
      <div className="card p-4 sm:p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="font-medium">量化策略备选池</h2>
          {data && (
            <p className="text-xs text-bn-muted">
              共 {data.stats.total} · 本系统 {data.stats.system ?? data.stats.live} ·
              币安备选 {data.stats.binance ?? data.stats.candidate} · 启用中{" "}
              {data.stats.enabled ?? data.stats.live}
            </p>
          )}
        </div>
        <p className="mt-2 text-sm text-bn-muted">
          {data?.hint ||
            "币安量化策略已入库为备选，全部未启用；后续按实盘情况再考虑启动。"}
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          {(
            [
              ["all", "全部"],
              ["system", "本系统"],
              ["binance", "币安备选"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setFilter(id)}
              className={`rounded px-3 py-1 text-xs transition ${
                filter === id
                  ? "bg-bn-yellow/15 text-bn-yellow"
                  : "border border-bn-border text-bn-muted hover:text-bn-text"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {error && <p className="mt-2 text-sm text-bn-red">{error}</p>}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {items.map((item) => (
          <article key={item.id} className="card flex flex-col gap-2 p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <h3 className="font-medium text-bn-text">{item.name}</h3>
              <div className="flex shrink-0 flex-col items-end gap-1 text-xs">
                <span className={statusClass(item.status)}>{item.status_label}</span>
                <span className={item.enabled ? "text-bn-green" : "text-bn-muted"}>
                  {item.enabled ? "已启用" : "未启用"}
                </span>
              </div>
            </div>
            <div className="flex flex-wrap gap-2 text-[10px] text-bn-muted">
              <span className="rounded border border-bn-border px-1.5 py-0.5">
                {item.category_label}
              </span>
              <span className="rounded border border-bn-border px-1.5 py-0.5">
                {item.source === "system" ? "本系统" : "币安"}
              </span>
              {item.market ? (
                <span className="rounded border border-bn-border px-1.5 py-0.5">
                  {item.market}
                </span>
              ) : null}
              {item.direction ? (
                <span className="rounded border border-bn-border px-1.5 py-0.5">
                  {item.direction}
                </span>
              ) : null}
            </div>
            <p className="text-sm leading-relaxed text-bn-muted">{item.summary}</p>
            {item.impl_notes ? (
              <p className="rounded border border-dashed border-bn-border bg-bn-bg/40 px-2 py-1.5 text-xs leading-relaxed text-bn-muted">
                实现要点：{item.impl_notes}
              </p>
            ) : null}
            {item.refs.length > 0 && (
              <p className="mt-auto font-mono text-[10px] leading-relaxed text-bn-muted/70">
                {item.refs.join(" · ")}
              </p>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}
