"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";

type PatternItem = {
  id: string;
  label: string;
  short: string;
  direction: string;
  description: string;
  binance_name?: string | null;
  enabled: boolean;
  mode: "scoring" | "chart_only" | "pending";
  score: number;
  score_is_magnitude?: boolean;
  alert_delta?: number;
  implemented: boolean;
  source: string;
};

type PatternCatalog = {
  master_enabled: boolean;
  hint?: string;
  items: PatternItem[];
  stats: {
    total: number;
    enabled: number;
    chart_only: number;
    pending: number;
    from_binance?: number;
  };
};

function dirLabel(d: string) {
  if (d === "bull") return "看涨";
  if (d === "bear") return "看跌";
  return "中性";
}

function dirClass(d: string) {
  if (d === "bull") return "text-bn-green";
  if (d === "bear") return "text-bn-red";
  return "text-bn-muted";
}

function modeLabel(mode: PatternItem["mode"]) {
  if (mode === "scoring") return "打分中";
  if (mode === "chart_only") return "仅标注";
  return "待实现";
}

export function PatternCatalogPanel() {
  const [data, setData] = useState<PatternCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await apiFetch<PatternCatalog>("/api/strategy/patterns");
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = async (item: PatternItem) => {
    if (!item.implemented || busyId) return;
    setBusyId(item.id);
    setError(null);
    try {
      const res = await apiFetch<{
        ok: boolean;
        catalog: PatternCatalog;
      }>("/api/strategy/patterns", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: item.id, enabled: !item.enabled }),
      });
      setData(res.catalog);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusyId(null);
    }
  };

  if (!data && !error) {
    return <div className="card py-16 text-center text-bn-muted">加载中…</div>;
  }

  return (
    <div className="space-y-4">
      <div className="card p-4 sm:p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="font-medium">K 线形态目录</h2>
          {data && (
            <p className="text-xs text-bn-muted">
              共 {data.stats.total} · 打分 {data.stats.enabled} · 仅标注{" "}
              {data.stats.chart_only}
              {data.stats.from_binance
                ? ` · 对齐币安 ${data.stats.from_binance}`
                : ""}
              {data.stats.pending > 0 ? ` · 待实现 ${data.stats.pending}` : ""}
              {!data.master_enabled ? " · 技术形态总开关已关" : ""}
            </p>
          )}
        </div>
        <p className="mt-2 text-sm text-bn-muted">
          {data?.hint ||
            "启用参与技术面打分；停用后不参与打分，仍在 K 线图上标注（半透明）。"}
        </p>
        {error && <p className="mt-2 text-sm text-bn-red">{error}</p>}
      </div>

      <div className="overflow-hidden rounded border border-bn-border">
        <div className="hidden grid-cols-[1fr_72px_88px_88px_100px] gap-2 border-b border-bn-border bg-bn-panel px-4 py-2 text-xs text-bn-muted sm:grid">
          <span>形态</span>
          <span>方向</span>
          <span>强度</span>
          <span>模式</span>
          <span className="text-right">启停</span>
        </div>
        <ul className="divide-y divide-bn-border">
          {(data?.items ?? []).map((item) => (
            <li
              key={item.id}
              className="grid gap-2 px-4 py-3 sm:grid-cols-[1fr_72px_88px_88px_100px] sm:items-center sm:gap-2"
            >
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-bn-text">{item.label}</span>
                  <span className="rounded border border-bn-border px-1.5 py-0.5 text-[10px] text-bn-muted">
                    {item.short}
                  </span>
                  {item.binance_name ? (
                    <span className="rounded border border-bn-yellow/40 px-1.5 py-0.5 text-[10px] text-bn-yellow">
                      币安
                    </span>
                  ) : (
                    <span className="rounded border border-bn-border px-1.5 py-0.5 text-[10px] text-bn-muted">
                      系统
                    </span>
                  )}
                  {!item.implemented && (
                    <span className="text-[10px] text-bn-yellow">待实现</span>
                  )}
                </div>
                <p className="mt-1 text-xs leading-relaxed text-bn-muted">
                  {item.description}
                </p>
                <p className="mt-0.5 font-mono text-[10px] text-bn-muted/70">{item.id}</p>
              </div>
              <div className={`text-sm ${dirClass(item.direction)}`}>
                {dirLabel(item.direction)}
              </div>
              <div className="text-sm">
                <div className="font-mono tabular-nums">{item.score}</div>
                <div className="text-[10px] text-bn-muted">
                  告警
                  {(item.alert_delta ?? 0) >= 0
                    ? `+${item.alert_delta ?? item.score}`
                    : `${item.alert_delta}`}
                  · 空头用强度
                </div>
              </div>
              <div className="text-sm text-bn-muted">{modeLabel(item.mode)}</div>
              <div className="flex justify-end">
                <button
                  type="button"
                  disabled={!item.implemented || busyId === item.id}
                  onClick={() => toggle(item)}
                  className={`rounded px-3 py-1.5 text-xs transition disabled:opacity-50 ${
                    item.enabled
                      ? "bg-bn-yellow/15 text-bn-yellow hover:bg-bn-yellow/25"
                      : "border border-bn-border text-bn-muted hover:text-bn-text"
                  }`}
                >
                  {busyId === item.id
                    ? "…"
                    : item.enabled
                      ? "已启用"
                      : "已停用"}
                </button>
              </div>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
