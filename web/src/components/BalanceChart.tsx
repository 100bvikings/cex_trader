"use client";

import { useMemo } from "react";
import {
  Area,
  AreaChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { fmtDateKey, fmtDateLabel, fmtMonthDay, fmtUsd } from "@/lib/format";

type Point = { timestamp: string; balance: number; event: string };

function dayKey(iso: string) {
  return fmtDateKey(iso);
}

function aggregateDaily(data: Point[]): Point[] {
  const byDay = new Map<string, Point>();
  for (const p of data) {
    const day = dayKey(p.timestamp);
    const prev = byDay.get(day);
    if (!prev || p.timestamp > prev.timestamp) {
      byDay.set(day, p);
    }
  }
  return Array.from(byDay.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([day, p]) => ({ ...p, timestamp: day }));
}

function fmtDayLabel(day: string) {
  return fmtMonthDay(`${day}T12:00:00Z`);
}

export default function BalanceChart({ data }: { data: Point[] }) {
  const chartData = useMemo(() => aggregateDaily(data), [data]);

  if (!chartData.length) {
    return (
      <div className="card flex h-56 items-center justify-center text-bn-muted sm:h-64">
        暂无资金曲线数据
      </div>
    );
  }

  return (
    <div className="card h-60 p-3 sm:h-72 sm:p-4">
      <div className="mb-3 text-sm font-medium text-bn-muted">模拟盘总资产曲线</div>
      <ResponsiveContainer width="100%" height="90%">
        <AreaChart data={chartData}>
          <defs>
            <linearGradient id="bal" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#f0b90b" stopOpacity={0.35} />
              <stop offset="100%" stopColor="#f0b90b" stopOpacity={0} />
            </linearGradient>
          </defs>
          <XAxis
            dataKey="timestamp"
            tick={{ fill: "#848e9c", fontSize: 10 }}
            tickFormatter={fmtDayLabel}
            minTickGap={24}
          />
          <YAxis
            tick={{ fill: "#848e9c", fontSize: 10 }}
            tickFormatter={(v) => `${(v / 1000).toFixed(0)}k`}
          />
          <Tooltip
            contentStyle={{ background: "#1e2329", border: "1px solid #2b3139" }}
            labelFormatter={(v) => fmtDateLabel(String(v))}
            formatter={(v: number) => [fmtUsd(v) + " USDT", "总资产"]}
          />
          <Area type="monotone" dataKey="balance" stroke="#f0b90b" fill="url(#bal)" strokeWidth={2} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
