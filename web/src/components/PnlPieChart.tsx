"use client";

import { useMemo } from "react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { displaySymbol, fmtUsd } from "@/lib/format";

type Slice = {
  symbol: string;
  pnl_usdt: number;
  abs_pnl_usdt?: number;
};

const COLORS = [
  "#f0b90b",
  "#0ecb81",
  "#f6465d",
  "#848e9c",
  "#1e80ff",
  "#a855f7",
  "#14b8a6",
  "#fb7185",
];

export default function PnlPieChart({ data }: { data: Slice[] }) {
  const chartData = useMemo(
    () =>
      data.map((d) => ({
        ...d,
        name: displaySymbol(d.symbol),
        value: Math.abs(d.pnl_usdt),
      })),
    [data],
  );

  if (!chartData.length) {
    return (
      <div className="card flex h-56 items-center justify-center text-bn-muted sm:h-72">
        暂无盈亏数据
      </div>
    );
  }

  return (
    <div className="card h-64 p-3 sm:h-80 sm:p-4">
      <div className="mb-3 text-sm font-medium text-bn-muted">币种盈亏分布</div>
      <ResponsiveContainer width="100%" height="88%">
        <PieChart>
          <Pie
            data={chartData}
            dataKey="value"
            nameKey="name"
            cx="50%"
            cy="50%"
            innerRadius={52}
            outerRadius={88}
            paddingAngle={2}
          >
            {chartData.map((entry, i) => (
              <Cell
                key={entry.symbol}
                fill={entry.pnl_usdt >= 0 ? COLORS[i % COLORS.length] : "#f6465d"}
                stroke="#1e2329"
              />
            ))}
          </Pie>
          <Tooltip
            contentStyle={{ background: "#1e2329", border: "1px solid #2b3139" }}
            formatter={(_v: number, _name, props) => {
              const pnl = props.payload?.pnl_usdt ?? 0;
              return [`${fmtUsd(pnl)} USDT`, props.payload?.name];
            }}
          />
        </PieChart>
      </ResponsiveContainer>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-bn-muted">
        {chartData.slice(0, 8).map((d, i) => (
          <span key={d.symbol} className="inline-flex items-center gap-1">
            <span
              className="inline-block h-2 w-2 rounded-full"
              style={{ background: d.pnl_usdt >= 0 ? COLORS[i % COLORS.length] : "#f6465d" }}
            />
            {d.name}:{" "}
            <span className={d.pnl_usdt >= 0 ? "text-bn-green" : "text-bn-red"}>
              {fmtUsd(d.pnl_usdt)}
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}
