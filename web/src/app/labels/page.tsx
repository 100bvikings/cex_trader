"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import LabelChart, {
  type ChartLabelMark,
  type LabelClickPayload,
  type LabelKline,
} from "@/components/LabelChart";
import { useVenue } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";
import { displaySymbol, fmtTime, tradingPair } from "@/lib/format";

const INTERVALS = ["1m", "5m", "15m", "1h", "4h"] as const;

type BrushMode = {
  side: "LONG" | "SHORT";
  quality: "good" | "bad";
  label: string;
  hint: string;
  className: string;
  activeClass: string;
};

const BRUSHES: BrushMode[] = [
  {
    side: "LONG",
    quality: "good",
    label: "好 · 做多",
    hint: "这个点位应该开多",
    className: "border-bn-green/40 text-bn-green",
    activeClass: "bg-bn-green/20 ring-1 ring-bn-green/50 border-bn-green",
  },
  {
    side: "SHORT",
    quality: "good",
    label: "好 · 做空",
    hint: "这个点位应该开空",
    className: "border-bn-red/40 text-bn-red",
    activeClass: "bg-bn-red/20 ring-1 ring-bn-red/50 border-bn-red",
  },
  {
    side: "LONG",
    quality: "bad",
    label: "坏 · 做多",
    hint: "这个点位不应做多",
    className: "border-bn-border text-bn-muted",
    activeClass: "bg-bn-panel ring-1 ring-bn-yellow/40 border-bn-yellow text-bn-yellow",
  },
  {
    side: "SHORT",
    quality: "bad",
    label: "坏 · 做空",
    hint: "这个点位不应做空",
    className: "border-bn-border text-bn-muted",
    activeClass: "bg-bn-panel ring-1 ring-bn-yellow/40 border-bn-yellow text-bn-yellow",
  },
];

type ChartLabel = {
  id: number;
  symbol: string;
  market: string;
  exchange: string;
  interval: string;
  bar_time: number;
  price: number;
  side: "LONG" | "SHORT";
  quality: "good" | "bad";
  note: string | null;
  created_at: string;
  updated_at: string;
};

type LabelsResponse = {
  items: ChartLabel[];
  total: number;
};

function barTimeLabel(unixSec: number) {
  return fmtTime(new Date(unixSec * 1000).toISOString());
}

function qualityBadge(quality: "good" | "bad") {
  return quality === "good" ? (
    <span className="rounded bg-bn-green/15 px-1.5 py-0.5 text-[10px] text-bn-green">好</span>
  ) : (
    <span className="rounded bg-bn-yellow/15 px-1.5 py-0.5 text-[10px] text-bn-yellow">坏</span>
  );
}

function sideBadge(side: "LONG" | "SHORT") {
  return side === "LONG" ? (
    <span className="rounded bg-bn-green/15 px-1.5 py-0.5 text-[10px] text-bn-green">多</span>
  ) : (
    <span className="rounded bg-bn-red/15 px-1.5 py-0.5 text-[10px] text-bn-red">空</span>
  );
}

export default function LabelsPage() {
  const { venue, venueQuery } = useVenue();
  const [symbolInput, setSymbolInput] = useState("BTCUSDT");
  const [symbol, setSymbol] = useState("BTCUSDT");
  const [interval, setInterval_] = useState<(typeof INTERVALS)[number]>("1h");
  const [klines, setKlines] = useState<LabelKline[]>([]);
  const [labels, setLabels] = useState<ChartLabel[]>([]);
  const [brushIdx, setBrushIdx] = useState(0);
  const [loadingChart, setLoadingChart] = useState(false);
  const [loadingLabels, setLoadingLabels] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filterQuality, setFilterQuality] = useState<"all" | "good" | "bad">("all");
  const [noteDraft, setNoteDraft] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editNote, setEditNote] = useState("");

  const brush = BRUSHES[brushIdx];
  const exchange = venue === "all" ? "binance" : venue;

  const loadKlines = useCallback(async (sym: string, iv: string) => {
    setLoadingChart(true);
    setError(null);
    try {
      const data = await apiFetch<LabelKline[]>(
        `/api/klines/${encodeURIComponent(sym)}?interval=${encodeURIComponent(iv)}&market=usdt_m&limit=500&venue=${encodeURIComponent(venueQuery)}`
      );
      setKlines(data);
    } catch (err) {
      setKlines([]);
      setError(err instanceof Error ? err.message : "加载 K 线失败");
    } finally {
      setLoadingChart(false);
    }
  }, [venueQuery]);

  const loadLabels = useCallback(async (sym: string) => {
    setLoadingLabels(true);
    try {
      const qs = new URLSearchParams({
        symbol: sym,
        exchange,
        limit: "500",
      });
      const data = await apiFetch<LabelsResponse>(`/api/chart-labels?${qs}`);
      setLabels(data.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载标注失败");
    } finally {
      setLoadingLabels(false);
    }
  }, [exchange]);

  useEffect(() => {
    void loadKlines(symbol, interval);
    void loadLabels(symbol);
  }, [symbol, interval, loadKlines, loadLabels]);

  const chartLabels: ChartLabelMark[] = useMemo(
    () =>
      labels
        .filter((l) => l.interval === interval)
        .map((l) => ({
          id: l.id,
          bar_time: l.bar_time,
          side: l.side,
          quality: l.quality,
          price: l.price,
        })),
    [labels, interval]
  );

  const visibleLabels = useMemo(() => {
    let rows = labels;
    if (filterQuality !== "all") {
      rows = rows.filter((l) => l.quality === filterQuality);
    }
    return rows;
  }, [labels, filterQuality]);

  const stats = useMemo(() => {
    const goodLong = labels.filter((l) => l.quality === "good" && l.side === "LONG").length;
    const goodShort = labels.filter((l) => l.quality === "good" && l.side === "SHORT").length;
    const badLong = labels.filter((l) => l.quality === "bad" && l.side === "LONG").length;
    const badShort = labels.filter((l) => l.quality === "bad" && l.side === "SHORT").length;
    return { total: labels.length, goodLong, goodShort, badLong, badShort };
  }, [labels]);

  const handleLoad = () => {
    const sym = tradingPair(symbolInput.trim());
    if (!sym) {
      setError("请输入交易对，例如 BTCUSDT");
      return;
    }
    setSymbol(sym);
    setSymbolInput(sym);
  };

  const handleBarClick = async (payload: LabelClickPayload) => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      const created = await apiFetch<ChartLabel>("/api/chart-labels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol,
          market: "usdt_m",
          exchange,
          interval,
          bar_time: payload.barTime,
          price: payload.price,
          side: brush.side,
          quality: brush.quality,
          note: noteDraft.trim() || null,
        }),
      });
      setLabels((prev) => [created, ...prev.filter((l) => l.id !== created.id)]);
      setNoteDraft("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存标注失败");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await apiFetch(`/api/chart-labels/${id}`, { method: "DELETE" });
      setLabels((prev) => prev.filter((l) => l.id !== id));
      if (editingId === id) setEditingId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const handleSaveNote = async (id: number) => {
    try {
      const updated = await apiFetch<ChartLabel>(`/api/chart-labels/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: editNote.trim() || null }),
      });
      setLabels((prev) => prev.map((l) => (l.id === id ? updated : l)));
      setEditingId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新备注失败");
    }
  };

  const handleExport = () => {
    const blob = new Blob([JSON.stringify({ symbol, exchange, labels }, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `chart-labels-${symbol}-${exchange}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold sm:text-2xl">K 线打标</h1>
          <p className="mt-1 text-sm text-bn-muted">
            选好方向与好坏，点击 K 线落点。「好」= 该点位应采取该方向；「坏」= 不应这样做。
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-xs text-bn-muted">
          <span className="rounded bg-bn-panel px-2 py-1">共 {stats.total}</span>
          <span className="rounded bg-bn-green/10 px-2 py-1 text-bn-green">好多 {stats.goodLong}</span>
          <span className="rounded bg-bn-red/10 px-2 py-1 text-bn-red">好空 {stats.goodShort}</span>
          <span className="rounded bg-bn-panel px-2 py-1">坏多 {stats.badLong}</span>
          <span className="rounded bg-bn-panel px-2 py-1">坏空 {stats.badShort}</span>
        </div>
      </div>

      <div className="card flex flex-col gap-3 p-3 sm:p-4">
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-xs text-bn-muted">
            交易对
            <input
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value.toUpperCase())}
              onKeyDown={(e) => e.key === "Enter" && handleLoad()}
              className="h-9 w-36 rounded border border-bn-border bg-bn-bg px-2 font-mono text-sm text-bn-text outline-none focus:border-bn-yellow"
              placeholder="BTCUSDT"
            />
          </label>
          <div className="flex flex-col gap-1 text-xs text-bn-muted">
            周期
            <div className="flex gap-1">
              {INTERVALS.map((iv) => (
                <button
                  key={iv}
                  type="button"
                  onClick={() => setInterval_(iv)}
                  className={`h-9 rounded border px-2.5 font-mono text-sm ${
                    interval === iv
                      ? "border-bn-yellow bg-bn-yellow/15 text-bn-yellow"
                      : "border-bn-border text-bn-muted hover:border-bn-muted"
                  }`}
                >
                  {iv}
                </button>
              ))}
            </div>
          </div>
          <button
            type="button"
            onClick={handleLoad}
            disabled={loadingChart}
            className="h-9 rounded bg-bn-yellow px-4 text-sm font-medium text-bn-bg disabled:opacity-50"
          >
            {loadingChart ? "加载中…" : "加载"}
          </button>
          <button
            type="button"
            onClick={handleExport}
            disabled={!labels.length}
            className="h-9 rounded border border-bn-border px-3 text-sm text-bn-muted hover:border-bn-muted disabled:opacity-40"
          >
            导出 JSON
          </button>
        </div>

        <div className="flex flex-col gap-2">
          <div className="text-xs text-bn-muted">画笔（当前：{brush.hint}）</div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {BRUSHES.map((b, i) => (
              <button
                key={b.label}
                type="button"
                onClick={() => setBrushIdx(i)}
                className={`rounded border px-3 py-2 text-left text-sm transition ${
                  brushIdx === i ? b.activeClass : b.className
                }`}
              >
                <div className="font-medium">{b.label}</div>
                <div className="mt-0.5 text-[11px] opacity-70">{b.hint}</div>
              </button>
            ))}
          </div>
        </div>

        <label className="flex flex-col gap-1 text-xs text-bn-muted">
          备注（可选，下一次点击一并写入）
          <input
            value={noteDraft}
            onChange={(e) => setNoteDraft(e.target.value)}
            className="h-9 rounded border border-bn-border bg-bn-bg px-2 text-sm text-bn-text outline-none focus:border-bn-yellow"
            placeholder="例如：穿 MA99 后假突破"
          />
        </label>

        {error && (
          <div className="rounded border border-bn-red/40 bg-bn-red/10 px-3 py-2 text-sm text-bn-red">
            {error}
          </div>
        )}
      </div>

      <div className="relative">
        {(loadingChart || saving) && (
          <div className="pointer-events-none absolute right-3 top-3 z-10 rounded bg-bn-bg/80 px-2 py-1 text-xs text-bn-muted">
            {saving ? "保存中…" : "加载 K 线…"}
          </div>
        )}
        <LabelChart klines={klines} labels={chartLabels} onBarClick={handleBarClick} />
        <p className="mt-2 text-xs text-bn-muted">
          当前 {displaySymbol(symbol)} · {interval} · {exchange}
          {chartLabels.length ? ` · 本周期标注 ${chartLabels.length}` : ""}
          。点击蜡烛落点；同时间点可多次标注（不同方向/好坏）。
        </p>
      </div>

      <div className="card p-3 sm:p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">
            标注列表
            {loadingLabels ? (
              <span className="ml-2 text-xs font-normal text-bn-muted">加载中…</span>
            ) : (
              <span className="ml-2 text-xs font-normal text-bn-muted">{visibleLabels.length}</span>
            )}
          </h2>
          <div className="flex gap-1 text-xs">
            {(["all", "good", "bad"] as const).map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => setFilterQuality(q)}
                className={`rounded border px-2 py-1 ${
                  filterQuality === q
                    ? "border-bn-yellow text-bn-yellow"
                    : "border-bn-border text-bn-muted"
                }`}
              >
                {q === "all" ? "全部" : q === "good" ? "仅好" : "仅坏"}
              </button>
            ))}
          </div>
        </div>

        {!visibleLabels.length ? (
          <div className="py-8 text-center text-sm text-bn-muted">暂无标注，选择画笔后点击 K 线</div>
        ) : (
          <div className="max-h-[420px] space-y-2 overflow-y-auto">
            {visibleLabels.map((lab) => (
              <div
                key={lab.id}
                className="flex flex-col gap-2 rounded border border-bn-border/60 bg-bn-bg/40 px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5 text-sm">
                    {qualityBadge(lab.quality)}
                    {sideBadge(lab.side)}
                    <span className="font-mono text-bn-text">{displaySymbol(lab.symbol)}</span>
                    <span className="text-xs text-bn-muted">{lab.interval}</span>
                    <span className="font-mono text-xs text-bn-muted">@{lab.price}</span>
                  </div>
                  <div className="text-xs text-bn-muted">
                    K 线 {barTimeLabel(lab.bar_time)} · 标注于 {fmtTime(lab.created_at)}
                  </div>
                  {editingId === lab.id ? (
                    <div className="flex flex-wrap gap-2 pt-1">
                      <input
                        value={editNote}
                        onChange={(e) => setEditNote(e.target.value)}
                        className="h-8 min-w-[12rem] flex-1 rounded border border-bn-border bg-bn-bg px-2 text-xs outline-none focus:border-bn-yellow"
                      />
                      <button
                        type="button"
                        onClick={() => void handleSaveNote(lab.id)}
                        className="h-8 rounded bg-bn-yellow px-2 text-xs text-bn-bg"
                      >
                        保存
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingId(null)}
                        className="h-8 rounded border border-bn-border px-2 text-xs text-bn-muted"
                      >
                        取消
                      </button>
                    </div>
                  ) : lab.note ? (
                    <div className="text-xs text-bn-text/80">{lab.note}</div>
                  ) : null}
                </div>
                <div className="flex shrink-0 gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingId(lab.id);
                      setEditNote(lab.note || "");
                    }}
                    className="rounded border border-bn-border px-2 py-1 text-xs text-bn-muted hover:border-bn-muted"
                  >
                    备注
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(lab.id)}
                    className="rounded border border-bn-red/40 px-2 py-1 text-xs text-bn-red hover:bg-bn-red/10"
                  >
                    删除
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
