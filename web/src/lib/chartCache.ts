import { apiFetch } from "@/lib/api";
import type { ChartPayload } from "@/components/SymbolChart";

const chartCache = new Map<string, ChartPayload>();
const inflight = new Map<string, Promise<ChartPayload>>();

export function chartCacheKey(symbol: string, interval: string) {
  return `${symbol}:${interval}`;
}

export function prefetchChart(symbol: string, interval = "5m") {
  fetchChartProgressive(symbol, interval).catch(() => {});
}

function chartPath(symbol: string, interval: string, phase: "klines" | "full") {
  return `/api/chart/${symbol}?interval=${interval}&limit=200&phase=${phase}`;
}

export async function fetchChartProgressive(
  symbol: string,
  interval: string,
  onPartial?: (data: ChartPayload) => void,
  signal?: AbortSignal
): Promise<ChartPayload> {
  const key = chartCacheKey(symbol, interval);
  const hit = chartCache.get(key);
  if (hit?.phase === "full" || (hit && !hit.phase && hit.momentum)) {
    return hit;
  }

  const pending = inflight.get(key);
  if (pending) return pending;

  const req = (async () => {
    const klines = await apiFetch<ChartPayload>(chartPath(symbol, interval, "klines"), { signal });
    onPartial?.(klines);
    chartCache.set(key, klines);

    const full = await apiFetch<ChartPayload>(chartPath(symbol, interval, "full"), { signal });
    chartCache.set(key, full);
    return full;
  })()
    .finally(() => {
      inflight.delete(key);
    });

  inflight.set(key, req);
  return req;
}

/** @deprecated use fetchChartProgressive */
export function fetchChart(
  symbol: string,
  interval: string,
  signal?: AbortSignal
): Promise<ChartPayload> {
  return fetchChartProgressive(symbol, interval, undefined, signal);
}

export function getCachedChart(symbol: string, interval: string): ChartPayload | undefined {
  return chartCache.get(chartCacheKey(symbol, interval));
}
