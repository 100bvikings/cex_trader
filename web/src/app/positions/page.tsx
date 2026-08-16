"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import BalanceChart from "@/components/BalanceChart";
import { apiFetch } from "@/lib/api";
import { fmtPct, fmtTime, fmtUsd, displaySymbol } from "@/lib/format";

type Position = {
  id: number;
  symbol: string;
  entry_price: number;
  entry_cost_usdt: number;
  quantity: number;
  peak_price: number;
  entry_time: string;
  mark_price?: number;
  value_usdt?: number;
  pnl_usdt?: number;
  pnl_pct?: number;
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div className="card w-full max-w-md p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onClick={onClose}>
      <div
        className="card w-full max-w-md p-6 shadow-xl"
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

function PositionCard({
  p,
  onCloseClick,
}: {
  p: Position;
  onCloseClick: () => void;
}) {
  const mark = p.mark_price ?? p.entry_price;
  const value = p.value_usdt ?? p.quantity * mark;
  const pnlPct = p.pnl_pct ?? ((mark - p.entry_price) / p.entry_price) * 100;
  const peakPnlPct = ((p.peak_price - p.entry_price) / p.entry_price) * 100;

  return (
    <div
      data-position-card
      className="card w-72 shrink-0 snap-start p-5 sm:w-80"
    >
      <div className="flex items-start justify-between">
        <Link href={`/symbol/${p.symbol}`} className="font-mono text-lg font-bold hover:text-bn-yellow">
          {displaySymbol(p.symbol)}
        </Link>
        <span className="rounded bg-bn-bg px-2 py-0.5 text-xs text-bn-muted">OPEN</span>
      </div>
      <div className="mt-4 grid grid-cols-2 gap-3 text-sm">
        <div>
          <div className="text-bn-muted">入场价</div>
          <div className="font-mono">{p.entry_price.toPrecision(6)}</div>
        </div>
        <div>
          <div className="text-bn-muted">现价</div>
          <div className="font-mono">{mark.toPrecision(6)}</div>
        </div>
        <div>
          <div className="text-bn-muted">持仓市值</div>
          <div className="font-mono">{fmtUsd(value)} U</div>
        </div>
        <div>
          <div className="text-bn-muted">浮动盈亏</div>
          <div className={`font-mono ${pnlPct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
            {fmtPct(pnlPct)}
          </div>
        </div>
        <div>
          <div className="text-bn-muted">成本</div>
          <div className="font-mono">{fmtUsd(p.entry_cost_usdt)} U</div>
        </div>
        <div>
          <div className="text-bn-muted">峰值浮盈</div>
          <div className={`font-mono ${peakPnlPct >= 0 ? "text-bn-green" : "text-bn-red"}`}>
            {fmtPct(peakPnlPct)}
          </div>
        </div>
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
  const [closingPosition, setClosingPosition] = useState<Position | null>(null);
  const [cashModal, setCashModal] = useState<"deposit" | "withdraw" | null>(null);
  const [batchConfirm, setBatchConfirm] = useState(false);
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

  const closeAll = async () => {
    setBatchError("");
    setBatchLoading(true);
    try {
      const res = await apiFetch<CloseAllResult>("/api/positions/close-all", { method: "POST" });
      setBatchResult(res);
      refresh();
    } catch (e) {
      setBatchError(e instanceof Error ? e.message : "批量平仓失败");
    } finally {
      setBatchLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">持仓</h1>
        <div className="flex flex-wrap items-center gap-2">
          {portfolio && (
            <div className="rounded border border-bn-border bg-bn-bg/50 px-3 py-1.5 text-sm">
              <span className="text-bn-muted">可用现金 </span>
              <span className="font-mono font-medium">{fmtUsd(portfolio.cash_usdt)} U</span>
              <span className="mx-2 text-bn-border">|</span>
              <span className="text-bn-muted">总资产 </span>
              <span className="font-mono">{fmtUsd(portfolio.total_usdt)} U</span>
            </div>
          )}
          <button
            type="button"
            onClick={() => setCashModal("deposit")}
            className="rounded border border-bn-green/50 bg-bn-green/10 px-4 py-2 text-sm text-bn-green hover:bg-bn-green/20"
          >
            充值
          </button>
          <button
            type="button"
            onClick={() => setCashModal("withdraw")}
            className="rounded border border-bn-yellow/50 bg-bn-yellow/10 px-4 py-2 text-sm text-bn-yellow hover:bg-bn-yellow/20"
          >
            提现
          </button>
          {positions.length > 0 && (
            <button
              type="button"
              onClick={() => {
                setBatchConfirm(true);
                setBatchResult(null);
                setBatchError("");
              }}
              className="rounded border border-bn-red/50 bg-bn-red/10 px-4 py-2 text-sm text-bn-red hover:bg-bn-red/20"
            >
              一键全部平仓
            </button>
          )}
        </div>
      </div>

      <BalanceChart data={curve} />

      {!positions.length ? (
        <div className="card py-16 text-center text-bn-muted">当前无持仓</div>
      ) : (
        <PositionsCarousel positions={positions} onCloseClick={setClosingPosition} />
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

      {batchConfirm && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          onClick={() => !batchLoading && setBatchConfirm(false)}
        >
          <div className="card w-full max-w-md p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <h2 className="text-lg font-semibold text-bn-red">一键全部平仓</h2>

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
                  onClick={() => setBatchConfirm(false)}
                  className="mt-4 w-full rounded border border-bn-border py-2 text-sm hover:border-bn-yellow"
                >
                  关闭
                </button>
              </div>
            ) : (
              <>
                <p className="mt-3 text-sm text-bn-muted">
                  将以市价卖出全部 {positions.length} 个持仓，此操作不可撤销。
                </p>
                {batchError && <p className="mt-2 text-sm text-bn-red">{batchError}</p>}
                <div className="mt-5 flex gap-3">
                  <button
                    type="button"
                    disabled={batchLoading}
                    onClick={() => setBatchConfirm(false)}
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
