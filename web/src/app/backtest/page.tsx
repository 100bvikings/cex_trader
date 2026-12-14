"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import StatCard from "@/components/StatCard";
import { apiFetch } from "@/lib/api";
import { displaySymbol, fmtShortTime, fmtTime } from "@/lib/format";

type Metrics = {
  trades: number;
  wins: number;
  losses: number;
  win_rate: number;
  net_pnl_usdt: number;
  return_pct: number;
  profit_factor: number | null;
  avg_win_usdt: number;
  avg_loss_usdt: number;
  fees_usdt: number;
  funding_usdt: number;
  avg_hold_hours: number;
  max_drawdown_pct?: number;
  final_equity_usdt?: number;
};

type Verdict = {
  status: "bootstrap" | "unchanged" | "improved" | "rejected" | "rebaseline";
  reasons: string[];
  delta: Record<string, number> | null;
};

type Summary = {
  id: string;
  title: string;
  description?: string;
  created_at: string;
  pr?: number | null;
  branch?: string;
  head_commit?: string;
  dataset?: { months: string[]; warmup_months: string[]; interval: string; symbols: number };
  metrics: Metrics;
  baseline: { id: string; title?: string; metrics: Metrics } | null;
  verdict: Verdict;
  trades_hash: string;
};

type Trade = {
  symbol: string;
  side: "LONG" | "SHORT";
  entry_type: string;
  exit_type: string;
  entry_time: string;
  exit_time: string;
  entry_price: number;
  exit_price: number;
  net_pnl_usdt: number;
  roe_pct: number;
  hold_hours: number;
};

type Detail = {
  id: string;
  simulation?: { initial_balance_usdt?: number; slippage_bps?: number };
  result: {
    metrics: Metrics;
    by_month: Record<string, Metrics>;
    by_entry_type: Record<string, Metrics>;
    by_exit_type: Record<string, Metrics>;
    by_side: Record<string, Metrics>;
    equity_curve: { date: string; equity: number }[];
    worst_trades: Trade[];
    best_trades: Trade[];
  };
};

type ListResponse = {
  items: Summary[];
  current: Summary | null;
  gate: { require_net_pnl_increase?: boolean; require_win_rate_increase?: boolean; min_trades?: number };
};

const STATUS: Record<Verdict["status"], { label: string; cls: string }> = {
  bootstrap: { label: "首个基线", cls: "bg-bn-yellow/15 text-bn-yellow ring-bn-yellow/30" },
  unchanged: { label: "策略未变化", cls: "bg-bn-border text-bn-muted ring-bn-border" },
  improved: { label: "提升 · 已放行", cls: "bg-bn-green/15 text-bn-green ring-bn-green/30" },
  rejected: { label: "未提升 · 禁止合并", cls: "bg-bn-red/15 text-bn-red ring-bn-red/35" },
  rebaseline: { label: "基线重建 · 需审阅", cls: "bg-orange-500/15 text-orange-400 ring-orange-500/30" },
};

const TYPE_LABEL: Record<string, string> = {
  FUT_TECH_LONG: "技术共振多",
  FUT_TECH_SHORT: "技术共振空",
  FUT_SCALP_REBOUND: "急跌反弹多",
  FUT_SCALP_EXHAUST: "急拉回撤空",
  FUT_STOP_LOSS: "止损",
  FUT_BREAKEVEN_STOP: "保本止损",
  FUT_STALE_ENTRY_EXIT: "久不盈利离场",
  FUT_CORE_TREND_EXIT: "底仓趋势失效",
  FUT_MA_INVALIDATION: "均线失效",
  FUT_TRAILING_STOP: "移动止盈",
  FUT_TIME_STOP: "超时平仓",
  FUT_TAKE_PROFIT: "止盈",
  FUT_PARTIAL_TAKE_PROFIT: "分批止盈",
  FUT_SPIKE_SCALP: "脉冲止盈",
  FUT_REPLACE_SLOT: "满仓替换",
  FUT_BACKTEST_END: "回测结束平仓",
  LONG: "做多",
  SHORT: "做空",
};

function typeLabel(t: string) {
  return TYPE_LABEL[t] || t;
}

function signed(n: number, digits = 2) {
  return `${n >= 0 ? "+" : ""}${n.toFixed(digits)}`;
}

function pnlClass(n: number) {
  return n > 0 ? "text-bn-green" : n < 0 ? "text-bn-red" : "text-bn-muted";
}

function StatusBadge({ status }: { status: Verdict["status"] }) {
  const s = STATUS[status] || STATUS.unchanged;
  return (
    <span className={`inline-flex shrink-0 rounded px-2 py-0.5 text-xs font-medium ring-1 ${s.cls}`}>
      {s.label}
    </span>
  );
}

function Delta({ value, suffix = "", invert = false }: { value?: number; suffix?: string; invert?: boolean }) {
  if (value == null || Math.abs(value) < 1e-9) return null;
  const good = invert ? value < 0 : value > 0;
  return (
    <span className={`ml-1 text-[11px] ${good ? "text-bn-green" : "text-bn-red"}`}>
      ({signed(value)}
      {suffix})
    </span>
  );
}

function GroupTable({ title, data }: { title: string; data: Record<string, Metrics> }) {
  const rows = Object.entries(data || {});
  return (
    <div className="card overflow-hidden">
      <div className="border-b border-bn-border px-4 py-2.5 text-sm font-medium text-bn-muted">{title}</div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[420px] text-sm">
          <thead className="text-xs text-bn-muted">
            <tr className="border-b border-bn-border/60">
              <th className="px-4 py-2 text-left font-normal">分组</th>
              <th className="px-3 py-2 text-right font-normal">笔数</th>
              <th className="px-3 py-2 text-right font-normal">胜率</th>
              <th className="px-4 py-2 text-right font-normal">净盈利 U</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={4} className="px-4 py-4 text-center text-bn-muted">
                  无成交
                </td>
              </tr>
            )}
            {rows.map(([k, m]) => (
              <tr key={k} className="border-b border-bn-border/40 last:border-0">
                <td className="px-4 py-2">{typeLabel(k)}</td>
                <td className="px-3 py-2 text-right font-mono">{m.trades}</td>
                <td className="px-3 py-2 text-right font-mono">{m.win_rate.toFixed(1)}%</td>
                <td className={`px-4 py-2 text-right font-mono ${pnlClass(m.net_pnl_usdt)}`}>
                  {signed(m.net_pnl_usdt)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function TradeTable({ title, trades }: { title: string; trades: Trade[] }) {
  return (
    <div className="card overflow-hidden">
      <div className="border-b border-bn-border px-4 py-2.5 text-sm font-medium text-bn-muted">{title}</div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-sm">
          <thead className="text-xs text-bn-muted">
            <tr className="border-b border-bn-border/60">
              <th className="px-4 py-2 text-left font-normal">开仓时间</th>
              <th className="px-3 py-2 text-left font-normal">币种</th>
              <th className="px-3 py-2 text-left font-normal">入场 → 离场</th>
              <th className="px-3 py-2 text-right font-normal">持仓 h</th>
              <th className="px-3 py-2 text-right font-normal">ROE</th>
              <th className="px-4 py-2 text-right font-normal">净盈利 U</th>
            </tr>
          </thead>
          <tbody>
            {trades.map((t, i) => (
              <tr key={`${t.symbol}-${t.entry_time}-${i}`} className="border-b border-bn-border/40 last:border-0">
                <td className="px-4 py-2 whitespace-nowrap text-bn-muted">{fmtShortTime(t.entry_time)}</td>
                <td className="px-3 py-2 whitespace-nowrap">
                  <span className="font-mono">{displaySymbol(t.symbol)}</span>
                  <span className={`ml-1.5 text-xs ${t.side === "LONG" ? "text-bn-green" : "text-bn-red"}`}>
                    {t.side === "LONG" ? "多" : "空"}
                  </span>
                </td>
                <td className="px-3 py-2 whitespace-nowrap text-xs text-bn-muted">
                  {typeLabel(t.entry_type)} → {typeLabel(t.exit_type)}
                </td>
                <td className="px-3 py-2 text-right font-mono">{t.hold_hours.toFixed(1)}</td>
                <td className={`px-3 py-2 text-right font-mono ${pnlClass(t.roe_pct)}`}>{signed(t.roe_pct)}%</td>
                <td className={`px-4 py-2 text-right font-mono ${pnlClass(t.net_pnl_usdt)}`}>
                  {signed(t.net_pnl_usdt)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function EquityChart({ data, initial }: { data: { date: string; equity: number }[]; initial: number }) {
  if (!data.length) return null;
  return (
    <div className="card h-60 p-3 sm:h-72 sm:p-4">
      <div className="mb-3 text-sm font-medium text-bn-muted">回测资金曲线（USDT，北京时间按日）</div>
      <ResponsiveContainer width="100%" height="88%">
        <AreaChart data={data}>
          <defs>
            <linearGradient id="bt-eq" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#f0b90b" stopOpacity={0.3} />
              <stop offset="100%" stopColor="#f0b90b" stopOpacity={0} />
            </linearGradient>
          </defs>
          <XAxis
            dataKey="date"
            tick={{ fill: "#848e9c", fontSize: 10 }}
            tickFormatter={(d: string) => d.slice(5)}
            minTickGap={28}
          />
          <YAxis
            tick={{ fill: "#848e9c", fontSize: 10 }}
            domain={["auto", "auto"]}
            width={52}
            tickFormatter={(v: number) => v.toFixed(0)}
          />
          <ReferenceLine y={initial} stroke="#848e9c" strokeDasharray="4 4" />
          <Tooltip
            contentStyle={{ background: "#1e2329", border: "1px solid #2b3139" }}
            formatter={(v: number) => [`${v.toFixed(2)} U`, "权益"]}
          />
          <Area type="monotone" dataKey="equity" stroke="#f0b90b" fill="url(#bt-eq)" strokeWidth={2} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

function RecordDetail({ summary }: { summary: Summary }) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError(null);
    apiFetch<Detail>(`/api/backtests/${encodeURIComponent(summary.id)}`)
      .then((d) => !cancelled && setDetail(d))
      .catch((e: Error) => !cancelled && setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [summary.id]);

  const base = summary.baseline?.metrics;
  return (
    <section className="space-y-4">
      <div className="card p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold">{summary.title}</h2>
            <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-bn-muted">
              <span>{fmtTime(summary.created_at)}</span>
              {summary.branch && <span className="font-mono">{summary.branch}</span>}
              {summary.pr ? <span>PR #{summary.pr}</span> : null}
              {summary.head_commit && <span className="font-mono">{summary.head_commit.slice(0, 7)}</span>}
              <span className="font-mono">指纹 {summary.trades_hash}</span>
            </div>
            {summary.description && <p className="mt-2 text-sm text-bn-text/90">{summary.description}</p>}
          </div>
          <StatusBadge status={summary.verdict.status} />
        </div>
        <ul className="mt-3 space-y-1 text-sm">
          {summary.verdict.reasons.map((r) => (
            <li key={r} className="flex gap-2">
              <span className="text-bn-muted">•</span>
              <span>{r}</span>
            </li>
          ))}
        </ul>
        {base && (
          <div className="mt-3 text-xs text-bn-muted">
            对比基线：{summary.baseline?.title || summary.baseline?.id}（{base.trades} 笔 · 胜率{" "}
            {base.win_rate.toFixed(2)}% · 净盈利 {signed(base.net_pnl_usdt)} U）
          </div>
        )}
      </div>

      {error && <div className="card p-4 text-sm text-bn-red">加载明细失败：{error}</div>}
      {!detail && !error && <div className="card h-40 animate-pulse bg-bn-panel/50" />}
      {detail && (
        <>
          <EquityChart
            data={detail.result.equity_curve}
            initial={detail.simulation?.initial_balance_usdt ?? 2000}
          />
          <div className="grid gap-4 lg:grid-cols-2">
            <GroupTable title="按月份（开仓月，北京时间）" data={detail.result.by_month} />
            <GroupTable title="按入场信号" data={detail.result.by_entry_type} />
            <GroupTable title="按离场原因" data={detail.result.by_exit_type} />
            <GroupTable title="按方向" data={detail.result.by_side} />
          </div>
          <TradeTable title="亏损最大的 10 笔" trades={detail.result.worst_trades} />
          <TradeTable title="盈利最大的 10 笔" trades={detail.result.best_trades} />
        </>
      )}
    </section>
  );
}

export default function BacktestPage() {
  const [data, setData] = useState<ListResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<ListResponse>("/api/backtests")
      .then((d) => {
        setData(d);
        setSelected((cur) => cur ?? d.items[0]?.id ?? null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  const current = data?.current;
  const selectedSummary = useMemo(
    () => data?.items.find((r) => r.id === selected) ?? null,
    [data, selected],
  );
  const gate = data?.gate || {};
  const ds = current?.dataset;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">回测</h1>
          <p className="mt-1 text-sm text-bn-muted">
            每次策略调整都在同一份历史行情上回放实盘代码；结果有提升才允许合并。
          </p>
        </div>
      </div>

      <div className="card p-4 text-sm">
        <div className="mb-2 font-medium">合并规则（CI「回测门禁」强制检查）</div>
        <ul className="space-y-1 text-bn-text/90">
          <li>
            • 净盈利{gate.require_net_pnl_increase === false ? "不作要求" : "必须高于当前基线"}；胜率
            {gate.require_win_rate_increase ? "必须高于" : "不得低于"}当前基线；成交不少于{" "}
            {gate.min_trades ?? 0} 笔。
          </li>
          <li>• 回测成交明细与基线完全一致的 PR 视为「策略未变化」，直接放行，不新增记录。</li>
          <li>• 修改考卷（数据集、滑点等模拟参数）或回测引擎时标记为「基线重建」，需人工审阅。</li>
        </ul>
        <div className="mt-3 text-xs text-bn-muted">
          {ds ? (
            <>
              考卷：{ds.months[0]} ~ {ds.months[ds.months.length - 1]}（预热 {ds.warmup_months.join(", ") || "无"}），
              {ds.symbols} 个 USDT-M 永续，{ds.interval} K 线回放。
            </>
          ) : null}{" "}
          覆盖合约技术面开仓（1h 结构 + 4h 趋势、急跌急拉 scalp）与全部巡检平仓规则；告警跟单、泵后衰竭空、新币上线与现货暂不在回测范围。
        </div>
      </div>

      {error && <div className="card p-4 text-sm text-bn-red">加载失败：{error}</div>}
      {!data && !error && <div className="card h-32 animate-pulse bg-bn-panel/50" />}

      {data && !current && (
        <div className="card p-6 text-center text-sm text-bn-muted">
          还没有回测记录。运行 <code className="font-mono text-bn-text">python -m backtest.gate record --title &quot;说明&quot;</code>{" "}
          生成第一条基线。
        </div>
      )}

      {current && (
        <>
          <div>
            <div className="mb-2 text-sm text-bn-muted">当前基线：{current.title}</div>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <StatCard label="成交笔数" value={String(current.metrics.trades)} sub={`${current.metrics.wins} 胜 / ${current.metrics.losses} 负`} />
              <StatCard
                label="胜率"
                value={`${current.metrics.win_rate.toFixed(2)}%`}
                accent={current.metrics.win_rate >= 50 ? "green" : "yellow"}
              />
              <StatCard
                label="净盈利"
                value={`${signed(current.metrics.net_pnl_usdt)} U`}
                sub={`收益率 ${signed(current.metrics.return_pct)}%`}
                accent={current.metrics.net_pnl_usdt >= 0 ? "green" : "red"}
              />
              <StatCard
                label="盈亏比 PF"
                value={current.metrics.profit_factor != null ? current.metrics.profit_factor.toFixed(2) : "—"}
                sub={`均盈 ${signed(current.metrics.avg_win_usdt)} / 均亏 ${signed(current.metrics.avg_loss_usdt)}`}
              />
              <StatCard
                label="最大回撤"
                value={`${(current.metrics.max_drawdown_pct ?? 0).toFixed(2)}%`}
                sub={`手续费+滑点 ${current.metrics.fees_usdt.toFixed(2)} U`}
              />
            </div>
          </div>

          <div className="card overflow-hidden">
            <div className="border-b border-bn-border px-4 py-2.5 text-sm font-medium text-bn-muted">
              策略调整记录（点击查看明细）
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-sm">
                <thead className="text-xs text-bn-muted">
                  <tr className="border-b border-bn-border/60">
                    <th className="px-4 py-2 text-left font-normal">时间</th>
                    <th className="px-3 py-2 text-left font-normal">调整</th>
                    <th className="px-3 py-2 text-right font-normal">成交</th>
                    <th className="px-3 py-2 text-right font-normal">胜率</th>
                    <th className="px-3 py-2 text-right font-normal">净盈利 U</th>
                    <th className="px-3 py-2 text-right font-normal">回撤</th>
                    <th className="px-4 py-2 text-right font-normal">结论</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((r) => {
                    const d = r.verdict.delta || {};
                    const active = r.id === selected;
                    return (
                      <tr
                        key={r.id}
                        onClick={() => setSelected(r.id)}
                        className={`cursor-pointer border-b border-bn-border/40 last:border-0 transition ${
                          active ? "bg-bn-yellow/5" : "hover:bg-bn-bg/60"
                        }`}
                      >
                        <td className="px-4 py-2.5 whitespace-nowrap text-bn-muted">{fmtShortTime(r.created_at)}</td>
                        <td className="max-w-[280px] px-3 py-2.5">
                          <div className={`truncate ${active ? "text-bn-yellow" : ""}`}>{r.title}</div>
                          {r.pr ? <div className="text-xs text-bn-muted">PR #{r.pr}</div> : null}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono whitespace-nowrap">
                          {r.metrics.trades}
                          <Delta value={d.trades} />
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono whitespace-nowrap">
                          {r.metrics.win_rate.toFixed(2)}%
                          <Delta value={d.win_rate} suffix="%" />
                        </td>
                        <td className={`px-3 py-2.5 text-right font-mono whitespace-nowrap ${pnlClass(r.metrics.net_pnl_usdt)}`}>
                          {signed(r.metrics.net_pnl_usdt)}
                          <Delta value={d.net_pnl_usdt} />
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono whitespace-nowrap">
                          {(r.metrics.max_drawdown_pct ?? 0).toFixed(2)}%
                          <Delta value={d.max_drawdown_pct} suffix="%" invert />
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          <StatusBadge status={r.verdict.status} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {selectedSummary && <RecordDetail summary={selectedSummary} />}
        </>
      )}
    </div>
  );
}
