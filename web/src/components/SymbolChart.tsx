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

type LwcMarkerShape = "arrowUp" | "arrowDown" | "circle" | "square";

export type ChartMarker = {
  time: number;
  position: string;
  color: string;
  shape: string;
  text: string;
  kind?: string;
  alert_id?: number;
  order_no?: string | null;
};

export type ChartPayload = {
  phase?: "klines" | "full";
  display_interval: string;
  klines: { time: number; open: number; high: number; low: number; close: number }[];
  volume: { time: number; value: number; color?: string }[];
  ema20: { time: number; value: number }[];
  ema50: { time: number; value: number }[];
  rsi: { time: number; value: number }[];
  macd: {
    line: { time: number; value: number }[];
    signal: { time: number; value: number }[];
    histogram: { time: number; value: number; color?: string }[];
    markers: ChartMarker[];
  };
  markers: ChartMarker[];
  momentum?: {
    change_1m_pct: number;
    change_5m_pct: number;
    change_15m_pct: number;
    change_1h_pct: number;
    volume_ratio_5m: number;
    triggered_windows: string[];
    source_interval?: string;
  } | null;
  indicators_meta?: {
    ema_periods: number[];
    rsi_period: number;
    rsi_overbought: number;
    macd: number[];
  } | null;
};

function baseOptions(width: number, height: number) {
  return {
    layout: {
      background: { type: ColorType.Solid, color: "#1e2329" },
      textColor: "#848e9c",
    },
    grid: {
      vertLines: { color: "#2b3139" },
      horzLines: { color: "#2b3139" },
    },
    width,
    height,
    rightPriceScale: { borderColor: "#2b3139" },
    timeScale: { borderColor: "#2b3139", timeVisible: true },
    localization: chartLocalization(),
  };
}

function toMarkers(markers: ChartMarker[]) {
  return markers.map((m) => ({
    time: m.time as UTCTimestamp,
    position: m.position as "belowBar" | "aboveBar",
    color: m.color,
    shape: m.shape as LwcMarkerShape,
    text: m.text,
  }));
}

type ChartSeries = {
  mainChart: IChartApi;
  rsiChart: IChartApi;
  macdChart: IChartApi;
  candle: ISeriesApi<"Candlestick">;
  ema20: ISeriesApi<"Line">;
  ema50: ISeriesApi<"Line">;
  volume: ISeriesApi<"Histogram">;
  rsi: ISeriesApi<"Line">;
  macdHist: ISeriesApi<"Histogram">;
  macdLine: ISeriesApi<"Line">;
  macdSignal: ISeriesApi<"Line">;
};

function syncCharts(charts: IChartApi[]) {
  charts.forEach((source, idx) => {
    source.timeScale().subscribeVisibleLogicalRangeChange((range) => {
      if (!range) return;
      charts.forEach((target, j) => {
        if (j !== idx) target.timeScale().setVisibleLogicalRange(range);
      });
    });
  });
}

function applyChartData(series: ChartSeries, data: ChartPayload) {
  series.candle.setData(
    data.klines.map((k) => ({
      time: k.time as UTCTimestamp,
      open: k.open,
      high: k.high,
      low: k.low,
      close: k.close,
    })) as CandlestickData[]
  );
  if (data.ema20.length) {
    series.ema20.setData(data.ema20.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
  }
  if (data.ema50.length) {
    series.ema50.setData(data.ema50.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
  }
  series.volume.setData(
    data.volume.map((v) => ({
      time: v.time as UTCTimestamp,
      value: v.value,
      color: v.color,
    }))
  );
  series.candle.setMarkers(data.markers.length ? toMarkers(data.markers) : []);

  if (data.rsi.length) {
    series.rsi.setData(data.rsi.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
  }
  if (data.macd.histogram.length) {
    series.macdHist.setData(
      data.macd.histogram.map((h) => ({
        time: h.time as UTCTimestamp,
        value: h.value,
        color: h.color,
      }))
    );
    series.macdLine.setData(data.macd.line.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
    series.macdSignal.setData(data.macd.signal.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
    series.macdLine.setMarkers(data.macd.markers.length ? toMarkers(data.macd.markers) : []);
  }

  series.mainChart.timeScale().fitContent();
}

export default function SymbolChart({
  data,
  focusTime,
}: {
  data: ChartPayload | null;
  focusTime?: number | null;
}) {
  const mainRef = useRef<HTMLDivElement>(null);
  const rsiRef = useRef<HTMLDivElement>(null);
  const macdRef = useRef<HTMLDivElement>(null);
  const seriesRef = useRef<ChartSeries | null>(null);

  useEffect(() => {
    if (!mainRef.current || !rsiRef.current || !macdRef.current) return;

    const chartHeights = (width: number) => {
      // iPhone 16 Plus ~430px：主图略矮，避免一屏塞不下
      const narrow = width > 0 && width < 480;
      return {
        main: narrow ? 240 : 320,
        rsi: narrow ? 80 : 100,
        macd: narrow ? 90 : 110,
      };
    };
    const initialW = mainRef.current.clientWidth;
    const h0 = chartHeights(initialW);
    const mainChart = createChart(mainRef.current, baseOptions(initialW, h0.main));
    const candle = mainChart.addCandlestickSeries({
      upColor: "#0ecb81",
      downColor: "#f6465d",
      borderUpColor: "#0ecb81",
      borderDownColor: "#f6465d",
      wickUpColor: "#0ecb81",
      wickDownColor: "#f6465d",
    });
    const ema20 = mainChart.addLineSeries({ color: "#f0b90b", lineWidth: 1, title: "EMA20" });
    const ema50 = mainChart.addLineSeries({ color: "#b48cff", lineWidth: 1, title: "EMA50" });
    const volume = mainChart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    mainChart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

    const rsiChart = createChart(rsiRef.current, baseOptions(rsiRef.current.clientWidth, h0.rsi));
    const rsi = rsiChart.addLineSeries({ color: "#58a6ff", lineWidth: 1, title: "RSI" });
    rsi.createPriceLine({ price: 70, color: "#848e9c", lineWidth: 1, lineStyle: 2, title: "70" });
    rsi.createPriceLine({ price: 92, color: "#f6465d", lineWidth: 1, lineStyle: 2, title: "92" });

    const macdChart = createChart(macdRef.current, baseOptions(macdRef.current.clientWidth, h0.macd));
    const macdHist = macdChart.addHistogramSeries({ title: "MACD" });
    const macdLine = macdChart.addLineSeries({ color: "#58a6ff", lineWidth: 1, title: "DIF" });
    const macdSignal = macdChart.addLineSeries({ color: "#f0b90b", lineWidth: 1, title: "DEA" });

    syncCharts([mainChart, rsiChart, macdChart]);

    seriesRef.current = {
      mainChart,
      rsiChart,
      macdChart,
      candle,
      ema20,
      ema50,
      volume,
      rsi,
      macdHist,
      macdLine,
      macdSignal,
    };

    const onResize = () => {
      const w = mainRef.current?.clientWidth ?? 0;
      const h = chartHeights(w);
      if (mainRef.current) mainChart.applyOptions({ width: w, height: h.main });
      if (rsiRef.current) rsiChart.applyOptions({ width: rsiRef.current.clientWidth, height: h.rsi });
      if (macdRef.current) {
        macdChart.applyOptions({ width: macdRef.current.clientWidth, height: h.macd });
      }
    };
    window.addEventListener("resize", onResize);

    if (data?.klines.length) {
      applyChartData(seriesRef.current, data);
    }

    return () => {
      window.removeEventListener("resize", onResize);
      seriesRef.current = null;
      mainChart.remove();
      rsiChart.remove();
      macdChart.remove();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- charts init once per mount
  }, []);

  useEffect(() => {
    const series = seriesRef.current;
    if (!series || !data?.klines.length) return;
    applyChartData(series, data);
  }, [data]);

  useEffect(() => {
    const series = seriesRef.current;
    if (!series || !focusTime || !data?.klines.length) return;
    const pad =
      data.display_interval === "1h" || data.display_interval === "4h"
        ? 3600 * 12
        : data.display_interval === "15m"
          ? 3600 * 4
          : 3600 * 2;
    series.mainChart.timeScale().setVisibleRange({
      from: (focusTime - pad) as UTCTimestamp,
      to: (focusTime + pad / 2) as UTCTimestamp,
    });
  }, [focusTime, data]);

  if (!data?.klines.length) {
    return <div className="card flex h-96 items-center justify-center text-bn-muted">暂无 K 线</div>;
  }

  const m = data.momentum;
  const pct = (v: number) => (
    <span className={v >= 0 ? "text-bn-green" : "text-bn-red"}>
      {v >= 0 ? "+" : ""}
      {v.toFixed(2)}%
    </span>
  );
  const indicatorsReady = Boolean(data.indicators_meta && m);

  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-1 text-xs text-bn-muted sm:flex-row sm:items-center sm:justify-between">
        <span>
          动量面板固定 <span className="font-mono text-bn-yellow">5m</span> 数据（与评分引擎一致）
        </span>
        <span>K 线周期 {data.display_interval}</span>
      </div>
      {indicatorsReady && m ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <div className="card px-3 py-2 text-center">
              <div className="text-xs text-bn-muted">1m 动量</div>
              <div className="font-mono text-sm">{pct(m.change_1m_pct)}</div>
            </div>
            <div className="card px-3 py-2 text-center">
              <div className="text-xs text-bn-muted">5m 动量</div>
              <div className="font-mono text-sm">{pct(m.change_5m_pct)}</div>
            </div>
            <div className="card px-3 py-2 text-center">
              <div className="text-xs text-bn-muted">15m 动量</div>
              <div className="font-mono text-sm">{pct(m.change_15m_pct)}</div>
            </div>
            <div className="card px-3 py-2 text-center">
              <div className="text-xs text-bn-muted">1h 动量</div>
              <div className="font-mono text-sm">{pct(m.change_1h_pct)}</div>
            </div>
            <div className="card px-3 py-2 text-center">
              <div className="text-xs text-bn-muted">5m 量比</div>
              <div className="font-mono text-sm text-bn-yellow">{m.volume_ratio_5m.toFixed(2)}x</div>
            </div>
          </div>
          {m.triggered_windows.length > 0 && (
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="text-bn-muted">触发窗口</span>
              {m.triggered_windows.map((w) => (
                <span key={w} className="rounded bg-bn-yellow/15 px-2 py-0.5 font-mono text-bn-yellow">
                  {w}
                </span>
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-3 text-xs text-bn-muted">
            <span><span className="inline-block h-0.5 w-4 align-middle bg-[#f0b90b]" /> EMA{data.indicators_meta!.ema_periods[0]}</span>
            <span><span className="inline-block h-0.5 w-4 align-middle bg-[#b48cff]" /> EMA{data.indicators_meta!.ema_periods[1]}</span>
            <span><span className="inline-block h-0.5 w-4 align-middle bg-[#58a6ff]" /> RSI</span>
            <span><span className="inline-block h-0.5 w-4 align-middle bg-[#58a6ff]" /> MACD</span>
            <span>▲ 多告警</span>
            <span className="text-bn-red">▼ 空告警</span>
            <span className="text-bn-muted">▼ 平多 / ▲ 平空</span>
            <span className="text-bn-green">▲ 买入</span>
            <span className="text-bn-red">▼ 卖出</span>
            <span>○ 形态(实心打分/半透明仅标) / 金叉死叉</span>
          </div>
        </>
      ) : (
        <div className="card animate-pulse px-3 py-4 text-center text-xs text-bn-muted">
          指标与动量加载中…
        </div>
      )}
      <div className="card overflow-hidden p-2" ref={mainRef} />
      <div className="card overflow-hidden p-2" ref={rsiRef} />
      <div className="card overflow-hidden p-2" ref={macdRef} />
    </div>
  );
}
