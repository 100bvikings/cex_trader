"use client";

import { useEffect, useRef } from "react";
import {
  createChart,
  ColorType,
  IChartApi,
  ISeriesApi,
  CandlestickData,
  UTCTimestamp,
} from "lightweight-charts";
import { chartLocalization } from "@/lib/format";

export type LabelKline = {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
};

export type ChartLabelMark = {
  id: number;
  bar_time: number;
  side: "LONG" | "SHORT";
  quality: "good" | "bad";
  price: number;
};

export type LabelClickPayload = {
  barTime: number;
  price: number;
  open: number;
  high: number;
  low: number;
  close: number;
};

function markerStyle(side: "LONG" | "SHORT", quality: "good" | "bad") {
  const isLong = side === "LONG";
  if (quality === "good") {
    return {
      position: (isLong ? "belowBar" : "aboveBar") as "belowBar" | "aboveBar",
      color: isLong ? "#0ecb81" : "#f6465d",
      shape: (isLong ? "arrowUp" : "arrowDown") as "arrowUp" | "arrowDown",
      text: isLong ? "好多" : "好空",
    };
  }
  return {
    position: (isLong ? "belowBar" : "aboveBar") as "belowBar" | "aboveBar",
    color: "#848e9c",
    shape: "circle" as const,
    text: isLong ? "×多" : "×空",
  };
}

function nearestBar(klines: LabelKline[], time: number): LabelKline | null {
  if (!klines.length) return null;
  let best = klines[0];
  let bestDist = Math.abs(best.time - time);
  for (let i = 1; i < klines.length; i++) {
    const dist = Math.abs(klines[i].time - time);
    if (dist < bestDist) {
      best = klines[i];
      bestDist = dist;
    }
  }
  return best;
}

export default function LabelChart({
  klines,
  labels,
  onBarClick,
  height = 480,
}: {
  klines: LabelKline[];
  labels: ChartLabelMark[];
  onBarClick?: (payload: LabelClickPayload) => void;
  height?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const klinesRef = useRef(klines);
  const onClickRef = useRef(onBarClick);

  klinesRef.current = klines;
  onClickRef.current = onBarClick;

  // Always keep the chart host mounted so init runs once; swapping the empty-state
  // div for the chart div used to skip re-init when klines first arrived.
  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(ref.current, {
      layout: {
        background: { type: ColorType.Solid, color: "#1e2329" },
        textColor: "#848e9c",
      },
      grid: {
        vertLines: { color: "#2b3139" },
        horzLines: { color: "#2b3139" },
      },
      width: ref.current.clientWidth || 600,
      height,
      localization: chartLocalization(),
      timeScale: { timeVisible: true, borderColor: "#2b3139" },
      rightPriceScale: { borderColor: "#2b3139" },
      crosshair: {
        mode: 1,
      },
    });
    const series = chart.addCandlestickSeries({
      upColor: "#0ecb81",
      downColor: "#f6465d",
      borderUpColor: "#0ecb81",
      borderDownColor: "#f6465d",
      wickUpColor: "#0ecb81",
      wickDownColor: "#f6465d",
    });
    chartRef.current = chart;
    seriesRef.current = series;

    const handleClick = (param: {
      time?: unknown;
      point?: { x: number; y: number } | undefined;
    }) => {
      if (!param.time || !param.point || !seriesRef.current) return;
      const t =
        typeof param.time === "number"
          ? param.time
          : Number((param.time as { timestamp?: number }).timestamp ?? NaN);
      if (!Number.isFinite(t)) return;
      const bar = nearestBar(klinesRef.current, t);
      if (!bar) return;
      const rawPrice = seriesRef.current.coordinateToPrice(param.point.y);
      const price =
        rawPrice == null || !Number.isFinite(Number(rawPrice))
          ? bar.close
          : Number(rawPrice);
      onClickRef.current?.({
        barTime: bar.time,
        price,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
      });
    };
    chart.subscribeClick(handleClick);

    const onResize = () => {
      if (ref.current) chart.applyOptions({ width: ref.current.clientWidth });
    };
    window.addEventListener("resize", onResize);

    return () => {
      window.removeEventListener("resize", onResize);
      chartRef.current = null;
      seriesRef.current = null;
      chart.remove();
    };
  }, [height]);

  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;
    if (!klines.length) {
      series.setData([]);
      series.setMarkers([]);
      return;
    }
    series.setData(
      klines.map(
        (k) =>
          ({
            time: k.time as UTCTimestamp,
            open: k.open,
            high: k.high,
            low: k.low,
            close: k.close,
          }) as CandlestickData
      )
    );
    const times = new Set(klines.map((k) => k.time));
    const markers = [...labels]
      .filter((lab) => times.has(lab.bar_time))
      .sort((a, b) => a.bar_time - b.bar_time)
      .map((lab) => {
        const style = markerStyle(lab.side, lab.quality);
        return {
          time: lab.bar_time as UTCTimestamp,
          position: style.position,
          color: style.color,
          shape: style.shape,
          text: style.text,
        };
      });
    series.setMarkers(markers);
    chart.timeScale().fitContent();
  }, [klines, labels]);

  return (
    <div className="relative">
      <div className="card overflow-hidden p-2" ref={ref} style={{ minHeight: height }} />
      {!klines.length && (
        <div
          className="pointer-events-none absolute inset-0 flex items-center justify-center text-bn-muted"
          style={{ minHeight: height }}
        >
          暂无 K 线，请先加载交易对
        </div>
      )}
    </div>
  );
}
