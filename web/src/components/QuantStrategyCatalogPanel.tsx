"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type QuantItem = {
  id: string;
  name: string;
  status: string;
  status_label: string;
  category: string;
  category_label: string;
  summary: string;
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
  };
};

function statusClass(status: string) {
  if (status === "live") return "text-bn-green";
  if (status === "candidate") return "text-bn-yellow";
  return "text-bn-muted";
}

export function QuantStrategyCatalogPanel() {
  const [data, setData] = useState<QuantCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<QuantCatalog>("/api/strategy/quant-strategies")
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : "加载失败"));
  }, []);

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
              共 {data.stats.total} · 已落地 {data.stats.live} · 备选{" "}
              {data.stats.candidate}
            </p>
          )}
        </div>
        <p className="mt-2 text-sm text-bn-muted">
          {data?.hint ||
            "先展示本系统已有策略；币安量化策略截图补充后可加入 candidate，仅作优化参考。"}
        </p>
        {error && <p className="mt-2 text-sm text-bn-red">{error}</p>}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {(data?.items ?? []).map((item) => (
          <article key={item.id} className="card flex flex-col gap-2 p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <h3 className="font-medium text-bn-text">{item.name}</h3>
              <span className={`shrink-0 text-xs ${statusClass(item.status)}`}>
                {item.status_label}
              </span>
            </div>
            <div className="flex flex-wrap gap-2 text-[10px] text-bn-muted">
              <span className="rounded border border-bn-border px-1.5 py-0.5">
                {item.category_label}
              </span>
              <span className="rounded border border-bn-border px-1.5 py-0.5">
                {item.source === "system" ? "本系统" : item.source}
              </span>
            </div>
            <p className="text-sm leading-relaxed text-bn-muted">{item.summary}</p>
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
