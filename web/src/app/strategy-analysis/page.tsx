"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { pnlClass, signed, typeLabel, type TripMetrics } from "@/lib/strategy";

const MODES = [
  { id: "live", name: "实盘", dot: "bg-bn-green" },
  { id: "demo", name: "币安模拟盘", dot: "bg-sky-400" },
  { id: "paper", name: "本地纸面盘", dot: "bg-violet-400" },
  { id: "backtest", name: "回测基线", dot: "bg-bn-yellow" },
] as const;
const GROUPS = [
  { key: "by_entry_type", name: "开仓信号" },
  { key: "by_source", name: "信号来源" },
  { key: "by_side", name: "多空方向" },
  { key: "by_exit_type", name: "离场原因" },
] as const;
type Mode = (typeof MODES)[number];
type Group = (typeof GROUPS)[number]["key"];
type Book = { metrics: TripMetrics } & Record<Group, Record<string, TripMetrics>>;
type Analysis = {
  start: string | null;
  end: string;
  books: Partial<Record<Mode["id"], Book>>;
  baseline: { id: string; months: string[]; holdout_months?: string[] } | null;
};

function ModeLabel({ mode }: { mode: Mode }) {
  return (
    <span className="inline-flex items-center gap-2">
      <span className={`h-2 w-2 rounded-full ${mode.dot}`} />
      {mode.name}
    </span>
  );
}

function Overview({ mode, metrics, active, onClick }: {
  mode: Mode;
  metrics?: TripMetrics;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={`card flex flex-col gap-2 p-3 text-left transition sm:p-4 ${
        active ? "border-bn-yellow ring-1 ring-bn-yellow/30" : "hover:border-bn-muted"
      }`}
    >
      <span className="flex w-full flex-wrap items-center justify-between gap-1 text-sm">
        <ModeLabel mode={mode} />
        <span className="text-xs text-bn-muted">{metrics?.trades ?? 0} 笔</span>
      </span>
      {metrics?.trades ? (
        <>
          <span className={`font-mono text-lg font-semibold sm:text-2xl ${pnlClass(metrics.net_pnl_usdt)}`}>
            {signed(metrics.net_pnl_usdt)} <span className="text-xs font-normal">USDT</span>
          </span>
          <span className="flex w-full flex-wrap justify-between gap-1 text-xs text-bn-muted">
            <span>胜率 <span className="text-bn-text">{metrics.win_rate.toFixed(2)}%</span></span>
            <span>PF <span className="text-bn-text">{metrics.profit_factor?.toFixed(3) ?? "—"}</span></span>
          </span>
        </>
      ) : (
        <>
          <span className="text-lg text-bn-muted sm:text-2xl">—</span>
          <span className="text-xs text-bn-muted">{mode.id === "backtest" ? "暂无回测成交" : "区间内无完整平仓"}</span>
        </>
      )}
    </button>
  );
}

function Breakdown({ data, group, filter }: {
  data: Analysis;
  group: Group;
  filter: Mode["id"] | null;
}) {
  const modes = MODES.filter((m) => !filter || filter === m.id);
  const keys = new Set(modes.flatMap((mode) => Object.keys(data.books[mode.id]?.[group] ?? {})));
  if (!keys.size) {
    return (
      <div className="py-14 text-center text-sm text-bn-muted">
        {filter === "backtest" ? "当前基线没有可用的回测数据" : "暂无完整平仓记录，试试扩大日期范围或切换账户"}
      </div>
    );
  }
  const rows = [...keys].flatMap((key) => modes.flatMap((mode) => {
    const stats = data.books[mode.id]?.[group][key];
    return stats ? [{ key, mode, stats }] : [];
  }));
  const maxAbs = Math.max(...rows.map(({ stats }) => Math.abs(stats.net_pnl_usdt)), 0.01);
  const columns = "md:grid-cols-[1.3fr_1fr_0.65fr_0.8fr_1.6fr_0.65fr_0.8fr_0.9fr]";
  return (
    <div className="text-sm">
      <div className={`hidden gap-3 bg-bn-bg/40 px-5 py-3 text-right text-xs text-bn-muted md:grid ${columns}`}>
        <span className="text-left">{GROUPS.find((g) => g.key === group)?.name}</span>
        <span className="text-left">账户 / 基线</span>
        <span>平仓笔数</span><span>胜率</span><span>净盈亏 (U)</span>
        <span>盈亏比 PF</span><span>平均亏损 (U)</span><span>平均持仓</span>
      </div>
      {rows.map(({ key, mode, stats: s }) => (
        <div key={`${mode.id}:${key}`} className={`grid grid-cols-2 items-center gap-3 border-t border-bn-border px-4 py-4 text-right tabular-nums first:border-0 hover:bg-white/[0.02] md:px-5 ${columns}`}>
          <span className="break-words text-left font-medium" title={key}>{typeLabel(key)}</span>
          <span className="text-xs text-bn-muted md:text-left"><ModeLabel mode={mode} /></span>
          <span className="text-left md:text-right">
            <span className="mr-2 text-xs text-bn-muted md:hidden">平仓笔数</span>{s.trades}
          </span>
          <span><span className="mr-2 text-xs text-bn-muted md:hidden">胜率</span>{s.win_rate.toFixed(2)}%</span>
          <div className="col-span-2 flex items-center justify-between gap-2 md:col-span-1 md:flex-col md:items-end">
            <span className="text-xs text-bn-muted md:hidden">净盈亏 (U)</span>
            <span className={`font-mono font-medium ${pnlClass(s.net_pnl_usdt)}`}>{signed(s.net_pnl_usdt)}</span>
            <div aria-hidden className="relative h-1 w-1/2 rounded bg-bn-border md:w-full">
              <span className="absolute -top-0.5 left-1/2 h-2 w-px bg-bn-muted" />
              <span
                className={`absolute h-full rounded ${s.net_pnl_usdt < 0 ? "right-1/2 bg-bn-red" : "left-1/2 bg-bn-green"}`}
                style={{ width: `${50 * Math.abs(s.net_pnl_usdt) / maxAbs}%` }}
              />
            </div>
          </div>
          <span className="text-left md:text-right">
            <span className="mr-2 text-xs text-bn-muted md:hidden">盈亏比 PF</span>{s.profit_factor?.toFixed(3) ?? "—"}
          </span>
          <span><span className="mr-2 text-xs text-bn-muted md:hidden">平均亏损 (U)</span>{s.losses ? s.avg_loss_usdt.toFixed(2) : "—"}</span>
          <span className="text-left md:text-right">
            <span className="mr-2 text-xs text-bn-muted md:hidden">平均持仓</span>
            {s.avg_hold_hours < 1 ? `${Math.round(s.avg_hold_hours * 60)} 分钟` : `${s.avg_hold_hours.toFixed(2)} 小时`}
          </span>
        </div>
      ))}
    </div>
  );
}

export default function StrategyAnalysisPage() {
  const [days, setDays] = useState(30);
  const [group, setGroup] = useState<Group>("by_entry_type");
  const [filter, setFilter] = useState<Mode["id"] | null>(null);
  const [data, setData] = useState<Analysis | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setError("");
    setData(null);
    apiFetch<Analysis>(`/api/strategy/analysis?days=${days}`)
      .then((result) => { if (!cancelled) setData(result); })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : "加载失败"); });
    return () => { cancelled = true; };
  }, [days, refresh]);

  const months = data?.baseline?.months;
  const holdout = data?.baseline?.holdout_months;
  const backtestBook = data?.books?.backtest as
    | { metrics?: { trades: number }; metrics_is?: { trades: number; net_pnl_usdt: number }; metrics_oos?: { trades: number; net_pnl_usdt: number } }
    | undefined;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold sm:text-2xl">策略分析</h1>
        <div className="flex flex-wrap gap-1 text-sm">
          {[7, 30, 90, 0].map((n) => (
            <button key={n} type="button" aria-pressed={days === n} onClick={() => setDays(n)}
              className={`rounded-md px-2.5 py-2 sm:px-4 ${days === n ? "bg-bn-yellow/15 text-bn-yellow" : "text-bn-muted hover:text-bn-text"}`}>
              {n ? `近 ${n} 天` : "全部历史"}
            </button>
          ))}
          <button type="button" onClick={() => setRefresh((r) => r + 1)} className="rounded-md border border-bn-border px-3 text-bn-muted hover:text-bn-text">
            刷新
          </button>
        </div>
      </div>
      {error && <div role="alert" className="card p-4 text-bn-red">加载失败：{error}，请点击刷新重试。</div>}
      {!data && !error && <div className="card py-20 text-center text-bn-muted">汇总平仓记录中…</div>}
      {data && (
        <>
          <div className="flex flex-wrap justify-between gap-2 text-xs text-bn-muted">
            <span>币安 · 按最终平仓日（北京时间）｜{data.start ?? "最早记录"} 至 {data.end}</span>
            <Link href="/backtest" className="text-bn-yellow hover:underline">
              {months?.length
                ? `固定回测 ${months[0]} 至 ${months[months.length - 1]}${
                    holdout?.length ? `（样本外 ${holdout[0]}~${holdout[holdout.length - 1]}）` : ""
                  } · 不随日期切换`
                : "查看回测"}{" "}
              ↗
            </Link>
          </div>
          {backtestBook?.metrics_oos && (
            <div className="text-xs text-bn-muted">
              回测基线拆分：样本内 {backtestBook.metrics_is?.trades ?? "—"} 笔 ·{" "}
              {signed(backtestBook.metrics_is?.net_pnl_usdt ?? 0)} U；样本外 {backtestBook.metrics_oos.trades} 笔 ·{" "}
              {signed(backtestBook.metrics_oos.net_pnl_usdt)} U
            </div>
          )}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {MODES.map((mode) => (
              <Overview key={mode.id} mode={mode} metrics={data.books[mode.id]?.metrics}
                active={filter === mode.id} onClick={() => setFilter(filter === mode.id ? null : mode.id)} />
            ))}
          </div>
          <section className="card overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 p-3 sm:px-5">
              <div className="flex flex-wrap gap-1">
                {GROUPS.map(({ key, name }) => (
                  <button key={key} type="button" aria-pressed={group === key} onClick={() => setGroup(key)}
                    className={`rounded-md px-2 py-2 text-xs sm:px-4 sm:text-sm ${group === key ? "bg-bn-yellow text-black" : "text-bn-muted hover:text-bn-text"}`}>
                    {name}
                  </button>
                ))}
              </div>
              {filter ? (
                <button type="button" onClick={() => setFilter(null)} className="p-2 text-xs text-bn-yellow hover:underline">
                  显示全部账户与基线
                </button>
              ) : <span className="text-xs text-bn-muted">点击上方卡片可单独查看</span>}
            </div>
            <Breakdown data={data} group={group} filter={filter} />
          </section>
          <div className="space-y-1.5 text-xs leading-relaxed text-bn-muted">
            <p>仅统计有开仓记录且已全部平仓的仓位。分批平仓合并为一笔，按最后一次平仓原因归类。净盈亏使用成交净额，扣除已记录的资金费。</p>
            <p>PF = 总盈利 ÷ 总亏损绝对值，无亏损时显示「—」。回测仅覆盖币安合约技术策略，样本少时胜率波动较大。</p>
          </div>
        </>
      )}
    </div>
  );
}
