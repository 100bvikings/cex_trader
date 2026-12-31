import { fmtPct, fmtSignedUsd } from "@/lib/format";

type Props = {
  amount?: number | null;
  pct?: number | null;
  variant?: "table" | "mobile" | "compact";
};

const STYLES = {
  table: { box: "whitespace-nowrap", amount: "", pct: "text-xs" },
  mobile: { box: "whitespace-nowrap text-xs", amount: "", pct: "" },
  compact: {
    box: "whitespace-nowrap text-right leading-tight",
    amount: "text-[11px] lg:text-[10px] xl:text-[11px]",
    pct: "text-[10px]",
  },
};

function color(n: number) {
  return n >= 0 ? "text-bn-green" : "text-bn-red";
}

/** 交易记录盈亏：金额在上，百分比在下。 */
export default function TradePnl({ amount, pct, variant = "table" }: Props) {
  const s = STYLES[variant];
  return (
    <span className={`block font-mono ${s.box}`}>
      {amount != null && (
        <span className={`block ${s.amount} ${color(amount)}`}>
          {fmtSignedUsd(amount)}
          {variant !== "compact" && " U"}
        </span>
      )}
      {pct != null && <span className={`block ${s.pct} ${color(pct)}`}>{fmtPct(pct)}</span>}
    </span>
  );
}
