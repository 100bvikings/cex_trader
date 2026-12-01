"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import BalanceChart from "@/components/BalanceChart";
import { apiFetch } from "@/lib/api";
import { fmtPct, fmtTime, fmtUsd, displaySymbol } from "@/lib/format";

type Position = {
  id: number;
  symbol: string;
  market?: string;
  entry_price: number;
  entry_cost_usdt: number;
  quantity: number;
  peak_price: number;
  trough_price?: number | null;
  entry_time: string;
  mark_price?: number;
  value_usdt?: number;
  pnl_usdt?: number;
  pnl_pct?: number;
  position_side?: string | null;
  leverage?: number | null;
  margin_type?: string | null;
  margin_usdt?: number | null;
  liquidation_price?: number | null;
  funding_paid_usdt?: number | null;
};

type CloseResult = {
  ok: boolean;
  trade: {
    pnl_usdt: number;
    pnl_pct: number;
    balance_after: number;
    price: number;
  };
};

type CloseAllResult = {
  ok: boolean;
  closed: { symbol: string; pnl_usdt: number }[];
  failed: { symbol: string; error: string }[];
};

type Portfolio = {
  cash_usdt: number;
  total_usdt: number;
  positions_value_usdt: number;
  wallets?: { spot: number; usdt_m: number };
  futures_equity_usdt?: number;
  open_futures_positions?: number;
};

type TransferResult = {
  ok: boolean;
  from_wallet: string;
  to_wallet: string;
  amount: number;
  balances: { spot: number; usdt_m: number };
};

type CashAdjustResult = {
  ok: boolean;
  event: "deposit" | "withdraw";
  amount: number;
  cash_usdt: number;
};

const PCT_PRESETS = [25, 50, 75, 100];
const CASH_PRESETS = [100, 500, 1000, 5000];

function CashAdjustModal({
  mode,
  cashUsdt,
  onClose,
  onSuccess,
}: {
  mode: "deposit" | "withdraw";
  cashUsdt: number;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [amount, setAmount] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<CashAdjustResult | null>(null);

  const numAmount = Number(amount);
  const isDeposit = mode === "deposit";
  const title = isDeposit ? "充值 USDT" : "提现 USDT";
  const endpoint = isDeposit ? "/api/account/deposit" : "/api/account/withdraw";

  const submit = async () => {
    setError("");
    if (!numAmount || numAmount <= 0) {
      setError("请输入有效金额");
      return;
    }
    if (!isDeposit && numAmount > cashUsdt) {
      setError("提现金额不能超过可用现金");
      return;
    }
    setLoading(true);
    try {
      const res = await apiFetch<CashAdjustResult>(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ amount: numAmount }),
      });
      setResult(res);
      onSuccess();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] sm:items-center" onClick={onClose}>
      <div className="card max-h-[min(90dvh,40rem)] w-full max-w-md overflow-y-auto p-5 shadow-xl sm:p-6" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">{title}</h2>
          <button type="button" onClick={onClose} className="text-bn-muted hover:text-bn-text">
            ✕
          </button>
        </div>
        <p className="mt-2 text-xs text-bn-muted">
          模拟盘资金调整，不计入盈亏统计。当前可用现金 {fmtUsd(cashUsdt)} U
        </p>

        {result ? (
          <div className="mt-4 space-y-2 text-sm">
            <p className={isDeposit ? "text-bn-green" : "text-bn-yellow"}>
              {isDeposit ? "充值成功" : "提现成功"}
            </p>
            <p>
              {isDeposit ? "充值" : "提现"}{" "}
              <span className="font-mono">{fmtUsd(result.amount)} U</span>
            </p>
            <p>
              可用现金 <span className="font-mono">{fmtUsd(result.cash_usdt)} U</span>
            </p>
            <button
              type="button"
              onClick={onClose}
              className="mt-4 w-full rounded border border-bn-border py-2 text-sm hover:border-bn-yellow"
            >
              关闭
            </button>
          </div>
        ) : (
          <>
            <div className="mt-4 space-y-4 text-sm">
              <div>
                <label className="mb-1 block text-bn-muted">金额 (USDT)</label>
                <input
                  type="number"
                  step="any"
                  min="0"
                  placeholder="输入金额"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  className="w-full rounded border border-bn-border bg-bn-bg px-3 py-2 font-mono text-sm outline-none focus:border-bn-yellow"
                />
              </div>
              <div>
                <div className="mb-2 text-bn-muted">快捷金额</div>
                <div className="flex flex-wrap gap-2">
                  {CASH_PRESETS.map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => setAmount(String(n))}
                      className={`rounded px-3 py-1.5 text-xs ${
                        amount === String(n)
                          ? "bg-bn-yellow/20 text-bn-yellow border border-bn-yellow/40"
                          : "border border-bn-border text-bn-muted hover:text-bn-text"
                      }`}
                    >
                      {n}
                    </button>
                  ))}
                  {!isDeposit && cashUsdt > 0 && (
                    <button
                      type="button"
                      onClick={() => setAmount(String(Math.floor(cashUsdt * 100) / 100))}
                      className="rounded border border-bn-border px-3 py-1.5 text-xs text-bn-muted hover:text-bn-text"
                    >
                      全部
                    </button>
                  )}
                </div>
              </div>
            </div>

            {error && <p className="mt-3 text-sm text-bn-red">{error}</p>}

            <div className="mt-5 flex gap-3">
              <button
                type="button"
                onClick={onClose}
                className="flex-1 rounded border border-bn-border py-2 text-sm hover:border-bn-muted"
              >
                取消
              </button>
              <button
                type="button"
                disabled={loading || !numAmount || numAmount <= 0}
                onClick={submit}
                className={`flex-1 rounded border py-2 text-sm disabled:opacity-50 ${
                  isDeposit
                    ? "border-bn-green/50 bg-bn-green/10 text-bn-green hover:bg-bn-green/20"
                    : "border-bn-yellow/50 bg-bn-yellow/10 text-bn-yellow hover:bg-bn-yellow/20"
                }`}
              >
                {loading ? "提交中…" : `确认${isDeposit ? "充值" : "提现"}`}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function CloseModal({
  position,
  onClose,
  onSuccess,
}: {
  position: Position;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const mark = position.mark_price ?? position.entry_price;
  const [priceMode, setPriceMode] = useState<"market" | "limit">("market");
  const [limitPrice, setLimitPrice] = useState(String(mark));
  const [pct, setPct] = useState(100);
  const [customPct, setCustomPct] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<CloseResult | null>(null);

  const effectivePct = customPct !== "" ? Number(customPct) : pct;
  const sellQty = position.quantity * (effectivePct / 100);
  const estValue = sellQty * (priceMode === "market" ? mark : Number(limitPrice) || mark);

  const submit = async () => {
    setError("");
    setLoading(true);
    try {
      const body: Record<string, unknown> = {
        price_mode: priceMode,
        pct: effectivePct,
      };
      if (priceMode === "limit") {
        body.price = Number(limitPrice);
      }
      const res = await apiFetch<CloseResult>(`/api/positions/${position.id}/close`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      setResult(res);
      onSuccess();
    } catch (e) {
      setError(e instanceof Error ? e.message : "平仓失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] sm:items-center" onClick={onClose}>
      <div
        className="card max-h-[min(90dvh,40rem)] w-full max-w-md overflow-y-auto p-5 shadow-xl sm:p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">
            平仓 {displaySymbol(position.symbol)}
          </h2>
          <button type="button" onClick={onClose} className="text-bn-muted hover:text-bn-text">
            ✕
          </button>
        </div>

        {result ? (
          <div className="mt-4 space-y-2 text-sm">
            <p className="text-bn-green">平仓成功</p>
            <p>
              成交价 <span className="font-mono">{result.trade.price.toPrecision(6)}</span>
            </p>
            <p>
              盈亏{" "}
              <span className={`font-mono ${result.trade.pnl_usdt >= 0 ? "text-bn-green" : "text-bn-red"}`}>
                {fmtUsd(result.trade.pnl_usdt)} U ({fmtPct(result.trade.pnl_pct)})
              </span>
            </p>
            <p>
              余额 <span className="font-mono">{fmtUsd(result.trade.balance_after)} U</span>
            </p>
            <button
              type="button"
              onClick={onClose}
              className="mt-4 w-full rounded border border-bn-border py-2 text-sm hover:border-bn-yellow"
            >
              关闭
            </button>
          </div>
        ) : (
          <>
            <div className="mt-4 space-y-4 text-sm">
              <div>
                <div className="mb-2 text-bn-muted">价格方式</div>
                <div className="flex gap-2">
                  {(["market", "limit"] as const).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setPriceMode(mode)}
                      className={`rounded px-3 py-1.5 text-xs ${
                        priceMode === mode
                          ? "bg-bn-yellow/20 text-bn-yellow border border-bn-yellow/40"
                          : "border border-bn-border text-bn-muted hover:text-bn-text"
                      }`}
                    >
                      {mode === "market" ? "市价" : "指定价"}
                    </button>
                  ))}
                </div>
              </div>

              {priceMode === "limit" && (
                <div>
                  <label className="mb-1 block text-bn-muted">卖出价格 (USDT)</label>
                  <input
                    type="number"
                    step="any"
                    min="0"
                    value={limitPrice}
                    onChange={(e) => setLimitPrice(e.target.value)}
                    className="w-full rounded border border-bn-border bg-bn-bg px-3 py-2 font-mono text-sm outline-none focus:border-bn-yellow"
                  />
                  <button
                    type="button"
                    onClick={() => setLimitPrice(String(mark))}
                    className="mt-1 text-xs text-bn-muted hover:text-bn-yellow"
                  >
                    填入现价 {mark.toPrecision(6)}
                  </button>
                </div>
              )}

              <div>
                <div className="mb-2 text-bn-muted">卖出比例</div>
                <div className="flex flex-wrap gap-2">
                  {PCT_PRESETS.map((n) => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => {
                        setPct(n);
                        setCustomPct("");
                      }}
                      className={`rounded px-3 py-1.5 text-xs ${
                        customPct === "" && pct === n
                          ? "bg-bn-yellow/20 text-bn-yellow border border-bn-yellow/40"
                          : "border border-bn-border text-bn-muted hover:text-bn-text"
                      }`}
                    >
                      {n}%
                    </button>
                  ))}
                </div>
                <input
                  type="number"
                  min={1}
                  max={100}
                  placeholder="自定义 %"
                  value={customPct}
                  onChange={(e) => setCustomPct(e.target.value)}
                  className="mt-2 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 font-mono text-sm outline-none focus:border-bn-yellow"
                />
              </div>

              <div className="rounded border border-bn-border/60 bg-bn-bg/50 px-3 py-2 text-xs text-bn-muted">
                预计卖出 {sellQty.toPrecision(6)} · 约 {fmtUsd(estValue)} U
                {priceMode === "market" && ` · 市价 ${mark.toPrecision(6)}`}
              </div>
            </div>

            {error && <p className="mt-3 text-sm text-bn-red">{error}</p>}

            <div className="mt-5 flex gap-3">
              <button
                type="button"
                onClick={onClose}
                className="flex-1 rounded border border-bn-border py-2 text-sm hover:border-bn-muted"
              >
                取消
              </button>
              <button
                type="button"
                disabled={loading || effectivePct <= 0 || effectivePct > 100}
                onClick={submit}
                className="flex-1 rounded border border-bn-red/50 bg-bn-red/10 py-2 text-sm text-bn-red hover:bg-bn-red/20 disabled:opacity-50"
              >
                {loading ? "提交中…" : `确认平仓 ${effectivePct}%`}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function TransferModal({
  wallets,
  onClose,
  onSuccess,
}: {
  wallets: { spot: number; usdt_m: number };
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [direction, setDirection] = useState<"spot_to_fut" | "fut_to_spot">("spot_to_fut");
  const [amount, setAmount] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<TransferResult | null>(null);

  const fromWallet = direction === "spot_to_fut" ? "spot" : "usdt_m";
  const toWallet = direction === "spot_to_fut" ? "usdt_m" : "spot";
  const available = wallets[fromWallet];
  const numAmount = Number(amount);

  const submit = async () => {
    setError("");
    if (!numAmount || numAmount <= 0) {
      setError("请输入有效金额");
      return;
    }
    if (numAmount > available) {
      setError("余额不足");
      return;
    }
    setLoading(true);
    try {
      const res = await apiFetch<TransferResult>("/api/account/transfer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          from_wallet: fromWallet,
          to_wallet: toWallet,
          amount: numAmount,
        }),
      });
      setResult(res);
      onSuccess();
    } catch (e) {
      setError(e instanceof Error ? e.message : "划转失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] sm:items-center" onClick={onClose}>
      <div className="card max-h-[min(90dvh,40rem)] w-full max-w-md overflow-y-auto p-5 shadow-xl sm:p-6" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">钱包划转</h2>
          <button type="button" onClick={onClose} className="text-bn-muted hover:text-bn-text">
            ✕
          </button>
        </div>
        <p className="mt-2 text-xs text-bn-muted">现货 ↔ USDT-M 合约，对齐币安账户划转。</p>

        {result ? (
          <div className="mt-4 space-y-2 text-sm">
            <p className="text-bn-green">划转成功</p>
            <p>
              {result.from_wallet} → {result.to_wallet}{" "}
              <span className="font-mono">{fmtUsd(result.amount)} U</span>
            </p>
            <p className="text-xs text-bn-muted">
              现货 {fmtUsd(result.balances.spot)} · 合约 {fmtUsd(result.balances.usdt_m)}
            </p>
            <button
              type="button"
              onClick={onClose}
              className="mt-4 w-full rounded border border-bn-border py-2 text-sm hover:border-bn-yellow"
            >
              关闭
            </button>
          </div>
        ) : (
          <>
            <div className="mt-4 flex gap-2">
              {(
                [
                  ["spot_to_fut", "现货 → 合约"],
                  ["fut_to_spot", "合约 → 现货"],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setDirection(id)}
                  className={`flex-1 rounded px-3 py-1.5 text-xs ${
                    direction === id
                      ? "border border-bn-yellow/40 bg-bn-yellow/20 text-bn-yellow"
                      : "border border-bn-border text-bn-muted hover:text-bn-text"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
            <p className="mt-3 text-xs text-bn-muted">可用 {fmtUsd(available)} U</p>
            <input
              type="number"
              step="any"
              min="0"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              placeholder="划转金额"
              className="mt-2 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 font-mono text-sm outline-none focus:border-bn-yellow"
            />
            {error && <p className="mt-2 text-sm text-bn-red">{error}</p>}
            <div className="mt-5 flex gap-3">
              <button
                type="button"
                onClick={onClose}
                className="flex-1 rounded border border-bn-border py-2 text-sm hover:border-bn-muted"
              >
                取消
              </button>
              <button
                type="button"
                disabled={loading}
                onClick={submit}
                className="flex-1 rounded border border-bn-yellow/50 bg-bn-yellow/10 py-2 text-sm text-bn-yellow hover:bg-bn-yellow/20 disabled:opacity-50"
              >
                {loading ? "提交中…" : "确认划转"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function PositionCard({
  p,
  onCloseClick,
}: {
  p: Position;
  onCloseClick: () => void;
}) {
  const isFutures = (p.market || "spot") === "usdt_m";
  const mark = p.mark_price ?? p.entry_price;
  const value = p.value_usdt ?? p.quantity * mark;
  const pnlPct =
    p.pnl_pct ??
    (isFutures
      ? ((p.position_side || "LONG").toUpperCase() === "SHORT"
          ? (p.entry_price - mark) / p.entry_price
          : (mark - p.entry_price) / p.entry_price) * 100
      : ((mark - p.entry_price) / p.entry_price) * 100);
  const peakPnlPct = ((p.peak_price - p.entry_price) / p.entry_price) * 100;
  const side = (p.position_side || (isFutures ? "LONG" : "")).toUpperCase();

  return (
    <div
      data-position-card
      className="card w-[min(85vw,20rem)] shrink-0 snap-center p-4 sm:w-80 sm:snap-start sm:p-5"
    >
      <div className="flex items-start justify-between gap-2">
        <Link href={`/symbol/${p.symbol}`} className="font-mono text-lg font-bold hover:text-bn-yellow">
          {displaySymbol(p.symbol)}
        </Link>
        <div className="flex flex-col items-end gap-1">
          <span className="rounded bg-bn-bg px-2 py-0.5 text-xs text-bn-muted">
            {isFutures ? "USDT-M" : "SPOT"}
          </span>
          {isFutures && (
            <span
              className={`rounded px-2 py-0.5 text-xs ${
                side === "SHORT" ? "bg-bn-red/15 text-bn-red" : "bg-bn-green/15 text-bn-green"
              }`}
            >
              {side === "SHORT" ? "空" : "多"}
              {p.leverage ? ` ${p.leverage}x` : ""}
            </span>
          )}
        </div>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 text-sm">
        <div>
          <div className="text-bn-muted">入场价</div>
          <div className="font-mono">{p.entry_price.toPrecision(6)}</div>
        </div>
        <div>
          <div className="text-bn-muted">{isFutures ? "标记价" : "现价"}</div>
          <div className="font-mono">{mark.toPrecision(6)}</div>
        </div>
        <div>
          <div className="text-bn-muted">{isFutures ? "名义价值" : "持仓市值"}</div>
          <div className="font-mono">{fmtUsd(value)} U</div>
        </div>
        <div>
          <div className="text-bn-muted">浮动盈亏</div>
          <div className={`font-mono ${pnlPct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
            {fmtPct(pnlPct)}
          </div>
        </div>
        <div>
          <div className="text-bn-muted">{isFutures ? "保证金" : "成本"}</div>
          <div className="font-mono">
            {fmtUsd(isFutures ? p.margin_usdt ?? p.entry_cost_usdt : p.entry_cost_usdt)} U
          </div>
        </div>
        {isFutures ? (
          <div>
            <div className="text-bn-muted">强平价</div>
            <div className="font-mono">
              {p.liquidation_price ? p.liquidation_price.toPrecision(6) : "—"}
            </div>
          </div>
        ) : (
          <div>
            <div className="text-bn-muted">峰值浮盈</div>
            <div className={`font-mono ${peakPnlPct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
              {fmtPct(peakPnlPct)}
            </div>
          </div>
        )}
      </div>
      <div className="mt-3 flex items-center justify-between">
        <span className="text-xs text-bn-muted">{fmtTime(p.entry_time)}</span>
        <button
          type="button"
          onClick={onCloseClick}
          className="rounded border border-bn-red/40 px-3 py-1 text-xs text-bn-red hover:bg-bn-red/10"
        >
          平仓
        </button>
      </div>
    </div>
  );
}

function PositionsCarousel({
  positions,
  onCloseClick,
}: {
  positions: Position[];
  onCloseClick: (p: Position) => void;
}) {
  const trackRef = useRef<HTMLDivElement>(null);
  const [canPrev, setCanPrev] = useState(false);
  const [canNext, setCanNext] = useState(false);

  const updateArrows = () => {
    const el = trackRef.current;
    if (!el) return;
    const maxScroll = el.scrollWidth - el.clientWidth;
    setCanPrev(el.scrollLeft > 4);
    setCanNext(el.scrollLeft < maxScroll - 4);
  };

  useEffect(() => {
    updateArrows();
    const el = trackRef.current;
    if (!el) return;
    el.addEventListener("scroll", updateArrows, { passive: true });
    const ro = new ResizeObserver(updateArrows);
    ro.observe(el);
    return () => {
      el.removeEventListener("scroll", updateArrows);
      ro.disconnect();
    };
  }, [positions]);

  const scrollBy = (dir: -1 | 1) => {
    const el = trackRef.current;
    if (!el) return;
    const card = el.querySelector<HTMLElement>("[data-position-card]");
    const step = (card?.offsetWidth ?? 320) + 16;
    el.scrollBy({ left: dir * step, behavior: "smooth" });
  };

  return (
    <div className="relative">
      {canPrev && (
        <button
          type="button"
          aria-label="上一项"
          onClick={() => scrollBy(-1)}
          className="absolute left-0 top-1/2 z-10 -translate-y-1/2 rounded-full border border-bn-border bg-bn-panel/95 p-2 text-bn-muted shadow-lg transition hover:text-bn-yellow"
        >
          ‹
        </button>
      )}
      {canNext && (
        <button
          type="button"
          aria-label="下一项"
          onClick={() => scrollBy(1)}
          className="absolute right-0 top-1/2 z-10 -translate-y-1/2 rounded-full border border-bn-border bg-bn-panel/95 p-2 text-bn-muted shadow-lg transition hover:text-bn-yellow"
        >
          ›
        </button>
      )}
      <div
        ref={trackRef}
        className="positions-carousel flex snap-x snap-mandatory gap-4 overflow-x-auto scroll-smooth px-1 py-1"
      >
        {positions.map((p) => (
          <PositionCard key={p.id} p={p} onCloseClick={() => onCloseClick(p)} />
        ))}
      </div>
    </div>
  );
}

export default function PositionsPage() {
  const [positions, setPositions] = useState<Position[]>([]);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [curve, setCurve] = useState<{ timestamp: string; balance: number; event: string }[]>([]);
  const [marketTab, setMarketTab] = useState<"all" | "spot" | "usdt_m">("all");
  const [closingPosition, setClosingPosition] = useState<Position | null>(null);
  const [cashModal, setCashModal] = useState<"deposit" | "withdraw" | null>(null);
  const [transferOpen, setTransferOpen] = useState(false);
  const [batchMarket, setBatchMarket] = useState<"spot" | "usdt_m" | null>(null);
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchResult, setBatchResult] = useState<CloseAllResult | null>(null);
  const [batchError, setBatchError] = useState("");

  const refresh = useCallback(() => {
    apiFetch<Position[]>("/api/positions/open").then(setPositions);
    apiFetch<Portfolio>("/api/portfolio").then(setPortfolio).catch(() => {});
    apiFetch<{ timestamp: string; balance: number; event: string }[]>("/api/balance-curve")
      .then(setCurve)
      .catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 15000);
    return () => clearInterval(t);
  }, [refresh]);

  const visible = positions.filter((p) => {
    if (marketTab === "all") return true;
    return (p.market || "spot") === marketTab;
  });
  const spotCount = positions.filter((p) => (p.market || "spot") === "spot").length;
  const futCount = positions.filter((p) => p.market === "usdt_m").length;
  const wallets = portfolio?.wallets ?? {
    spot: portfolio?.cash_usdt ?? 0,
    usdt_m: 0,
  };

  const closeAll = async () => {
    if (!batchMarket) return;
    setBatchError("");
    setBatchLoading(true);
    try {
      const res = await apiFetch<CloseAllResult>("/api/positions/close-all", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ market: batchMarket }),
      });
      setBatchResult(res);
      refresh();
    } catch (e) {
      setBatchError(e instanceof Error ? e.message : "批量平仓失败");
    } finally {
      setBatchLoading(false);
    }
  };

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="space-y-3">
        <h1 className="text-xl font-semibold sm:text-2xl">持仓</h1>
        {portfolio && (
          <div className="grid grid-cols-3 gap-2 rounded border border-bn-border bg-bn-bg/50 p-3 text-center text-xs sm:flex sm:flex-wrap sm:items-center sm:gap-0 sm:px-3 sm:py-1.5 sm:text-left sm:text-sm">
            <div className="sm:inline">
              <div className="text-bn-muted sm:inline">现货 </div>
              <div className="font-mono font-medium sm:inline">{fmtUsd(wallets.spot)} U</div>
            </div>
            <div className="hidden text-bn-border sm:mx-2 sm:inline">|</div>
            <div className="sm:inline">
              <div className="text-bn-muted sm:inline">合约 </div>
              <div className="font-mono font-medium sm:inline">{fmtUsd(wallets.usdt_m)} U</div>
            </div>
            <div className="hidden text-bn-border sm:mx-2 sm:inline">|</div>
            <div className="sm:inline">
              <div className="text-bn-muted sm:inline">总资产 </div>
              <div className="font-mono sm:inline">{fmtUsd(portfolio.total_usdt)} U</div>
            </div>
          </div>
        )}
        <div className="mobile-nav-scroll flex gap-2 overflow-x-auto pb-1">
          <button
            type="button"
            onClick={() => setTransferOpen(true)}
            className="shrink-0 rounded border border-bn-border px-3 py-2 text-sm text-bn-text hover:border-bn-yellow sm:px-4"
          >
            划转
          </button>
          <button
            type="button"
            onClick={() => setCashModal("deposit")}
            className="shrink-0 rounded border border-bn-green/50 bg-bn-green/10 px-3 py-2 text-sm text-bn-green hover:bg-bn-green/20 sm:px-4"
          >
            充值
          </button>
          <button
            type="button"
            onClick={() => setCashModal("withdraw")}
            className="shrink-0 rounded border border-bn-yellow/50 bg-bn-yellow/10 px-3 py-2 text-sm text-bn-yellow hover:bg-bn-yellow/20 sm:px-4"
          >
            提现
          </button>
          {spotCount > 0 && (
            <button
              type="button"
              onClick={() => {
                setBatchMarket("spot");
                setBatchResult(null);
                setBatchError("");
              }}
              className="shrink-0 rounded border border-bn-red/50 bg-bn-red/10 px-3 py-2 text-sm text-bn-red hover:bg-bn-red/20 sm:px-4"
            >
              现货一键平仓
            </button>
          )}
          {futCount > 0 && (
            <button
              type="button"
              onClick={() => {
                setBatchMarket("usdt_m");
                setBatchResult(null);
                setBatchError("");
              }}
              className="shrink-0 rounded border border-bn-red/50 bg-bn-red/10 px-3 py-2 text-sm text-bn-red hover:bg-bn-red/20 sm:px-4"
            >
              合约一键平仓
            </button>
          )}
        </div>
      </div>

      <div className="mobile-nav-scroll flex gap-2 overflow-x-auto pb-1">
        {(
          [
            ["all", `全部 (${positions.length})`],
            ["spot", `现货 (${spotCount})`],
            ["usdt_m", `合约 (${futCount})`],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setMarketTab(id)}
            className={`shrink-0 rounded px-3 py-1.5 text-xs ${
              marketTab === id
                ? "border border-bn-yellow/40 bg-bn-yellow/20 text-bn-yellow"
                : "border border-bn-border text-bn-muted hover:text-bn-text"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <BalanceChart data={curve} />

      {!visible.length ? (
        <div className="card py-16 text-center text-bn-muted">当前无持仓</div>
      ) : (
        <PositionsCarousel positions={visible} onCloseClick={setClosingPosition} />
      )}

      {closingPosition && (
        <CloseModal
          position={closingPosition}
          onClose={() => setClosingPosition(null)}
          onSuccess={refresh}
        />
      )}

      {cashModal && portfolio && (
        <CashAdjustModal
          mode={cashModal}
          cashUsdt={portfolio.cash_usdt}
          onClose={() => setCashModal(null)}
          onSuccess={refresh}
        />
      )}

      {transferOpen && (
        <TransferModal
          wallets={wallets}
          onClose={() => setTransferOpen(false)}
          onSuccess={refresh}
        />
      )}

      {batchMarket && (
        <div
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-4 pb-[max(1rem,env(safe-area-inset-bottom))] sm:items-center"
          onClick={() => !batchLoading && setBatchMarket(null)}
        >
          <div className="card max-h-[min(90dvh,40rem)] w-full max-w-md overflow-y-auto p-5 shadow-xl sm:p-6" onClick={(e) => e.stopPropagation()}>
            <h2 className="text-lg font-semibold text-bn-red">
              {batchMarket === "usdt_m" ? "合约一键平仓" : "现货一键平仓"}
            </h2>

            {batchResult ? (
              <div className="mt-4 space-y-2 text-sm">
                <p>
                  已平仓 {batchResult.closed.length} 笔
                  {batchResult.failed.length > 0 && `，失败 ${batchResult.failed.length} 笔`}
                </p>
                {batchResult.closed.map((t) => (
                  <div key={t.symbol} className="flex justify-between font-mono text-xs">
                    <span>{displaySymbol(t.symbol)}</span>
                    <span className={t.pnl_usdt >= 0 ? "text-bn-green" : "text-bn-red"}>
                      {fmtUsd(t.pnl_usdt)} U
                    </span>
                  </div>
                ))}
                <button
                  type="button"
                  onClick={() => setBatchMarket(null)}
                  className="mt-4 w-full rounded border border-bn-border py-2 text-sm hover:border-bn-yellow"
                >
                  关闭
                </button>
              </div>
            ) : (
              <>
                <p className="mt-3 text-sm text-bn-muted">
                  将以市价平掉全部{" "}
                  {batchMarket === "usdt_m" ? futCount : spotCount} 个
                  {batchMarket === "usdt_m" ? "合约" : "现货"}持仓，此操作不可撤销。
                </p>
                {batchError && <p className="mt-2 text-sm text-bn-red">{batchError}</p>}
                <div className="mt-5 flex gap-3">
                  <button
                    type="button"
                    disabled={batchLoading}
                    onClick={() => setBatchMarket(null)}
                    className="flex-1 rounded border border-bn-border py-2 text-sm hover:border-bn-muted disabled:opacity-50"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={batchLoading}
                    onClick={closeAll}
                    className="flex-1 rounded border border-bn-red/50 bg-bn-red/10 py-2 text-sm text-bn-red hover:bg-bn-red/20 disabled:opacity-50"
                  >
                    {batchLoading ? "平仓中…" : "确认全部平仓"}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
