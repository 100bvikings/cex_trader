import { apiFetch } from "@/lib/api";
import type { ChartPayload } from "@/components/SymbolChart";

const chartCache = new Map<string, ChartPayload>();
const inflight = new Map<string, Promise<ChartPayload>>();

export function chartCacheKey(
  symbol: string,
  interval: string,
  market = "usdt_m",
  venue = "binance",
) {
  return `${symbol}:${interval}:${market}:${venue}`;
}

export function prefetchChart(
  symbol: string,
  interval = "5m",
  market = "usdt_m",
  venue = "binance",
) {
  fetchChartProgressive(symbol, interval, undefined, undefined, market, venue).catch(
    () => {},
  );
}

function chartPath(
  symbol: string,
  interval: string,
  phase: "klines" | "full",
  market = "usdt_m",
  venue = "binance",
) {
  return `/api/chart/${symbol}?interval=${interval}&limit=200&phase=${phase}&market=${market}&venue=${encodeURIComponent(venue)}`;
}

export async function fetchChartProgressive(
  symbol: string,
  interval: string,
  onPartial?: (data: ChartPayload) => void,
  signal?: AbortSignal,
  market = "usdt_m",
  venue = "binance",
): Promise<ChartPayload> {
  const key = chartCacheKey(symbol, interval, market, venue);
  const hit = chartCache.get(key);
  if (hit?.phase === "full" || (hit && !hit.phase && hit.momentum)) {
    return hit;
  }

  const pending = inflight.get(key);
  if (pending) return pending;

  const req = (async () => {
    const klines = await apiFetch<ChartPayload>(
      chartPath(symbol, interval, "klines", market, venue),
      { signal },
    );
    onPartial?.(klines);
    chartCache.set(key, klines);

    const full = await apiFetch<ChartPayload>(
      chartPath(symbol, interval, "full", market, venue),
      { signal },
    );
    chartCache.set(key, full);
    return full;
  })().finally(() => {
    inflight.delete(key);
  });

  inflight.set(key, req);
  return req;
}

/** @deprecated use fetchChartProgressive */
export function fetchChart(
  symbol: string,
  interval: string,
  signal?: AbortSignal,
  market = "usdt_m",
  venue = "binance",
): Promise<ChartPayload> {
  return fetchChartProgressive(symbol, interval, undefined, signal, market, venue);
}

export function getCachedChart(
  symbol: string,
  interval: string,
  market = "usdt_m",
  venue = "binance",
): ChartPayload | undefined {
  return chartCache.get(chartCacheKey(symbol, interval, market, venue));
}
