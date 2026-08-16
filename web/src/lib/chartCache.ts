import { apiFetch } from "@/lib/api";
import type { ChartPayload } from "@/components/SymbolChart";

const chartCache = new Map<string, ChartPayload>();
const inflight = new Map<string, Promise<ChartPayload>>();

export function chartCacheKey(symbol: string, interval: string) {
  return `${symbol}:${interval}`;
}

export function prefetchChart(symbol: string, interval = "5m") {
  fetchChart(symbol, interval).catch(() => {});
}

export function fetchChart(
  symbol: string,
  interval: string,
  signal?: AbortSignal
): Promise<ChartPayload> {
  const key = chartCacheKey(symbol, interval);
  const hit = chartCache.get(key);
  if (hit) return Promise.resolve(hit);

  const pending = inflight.get(key);
  if (pending) return pending;

  const req = apiFetch<ChartPayload>(`/api/chart/${symbol}?interval=${interval}&limit=200`, { signal })
    .then((data) => {
      chartCache.set(key, data);
      return data;
    })
    .finally(() => {
      inflight.delete(key);
    });
  inflight.set(key, req);
  return req;
}

export function getCachedChart(symbol: string, interval: string): ChartPayload | undefined {
  return chartCache.get(chartCacheKey(symbol, interval));
}
