/** 与 core/alert_direction.py 对齐：告警建议方向（多 / 空 / 平多 / 平空） */

export type AlertDirection = "LONG" | "SHORT" | "EXIT_LONG" | "EXIT_SHORT";

const LONG_EXACT = new Set([
  "PUMP_USDT_M",
  "PUMP_SPOT",
  "RESONANCE",
  "UPBIT_LISTING",
  "LISTING_LIVE",
  "FUT_TECH_LONG",
  "FUT_SCALP_REBOUND",
]);

const SHORT_EXACT = new Set([
  "SHORT_SCORE_FOLLOW",
  "SHORT_EXHAUSTION",
  "FUT_TECH_SHORT",
  "FUT_SCALP_EXHAUST",
]);

const EXIT_EXACT = new Set([
  "MANUAL_CLOSE",
  "CLOSE_ALL",
  "STALE_CLEANUP",
  "DUST_SWEEP",
  "FUT_REPLACE_SLOT",
  "FUT_BACKTEST_END",
]);

const EXIT_PREFIXES = [
  "SELL_",
  "FUT_STOP",
  "FUT_TAKE",
  "FUT_TRAILING",
  "FUT_BREAKEVEN",
  "FUT_TIME",
  "FUT_STALE",
  "FUT_CORE",
  "FUT_MA_",
  "FUT_PARTIAL",
  "FUT_SPIKE",
  "CLOSE_",
  "STALE_",
  "DUST_",
];

function isExitType(at: string) {
  if (EXIT_EXACT.has(at)) return true;
  return EXIT_PREFIXES.some((p) => at.startsWith(p));
}

export function normalizePositionSide(side?: string | null): "LONG" | "SHORT" | null {
  if (!side) return null;
  const s = String(side).trim().toUpperCase().replace(/-/g, "_");
  if (s === "LONG" || s === "BUY" || s === "OPEN_LONG" || s === "CLOSE_LONG") return "LONG";
  if (s === "SHORT" || s === "OPEN_SHORT" || s === "CLOSE_SHORT") return "SHORT";
  if (s === "SELL") return "LONG";
  if (s.startsWith("CLOSE_LONG") || s.startsWith("OPEN_LONG") || s.startsWith("BUY")) return "LONG";
  if (s.startsWith("CLOSE_SHORT") || s.startsWith("OPEN_SHORT")) return "SHORT";
  if (s.startsWith("SELL")) return "LONG";
  return null;
}

function sideFromOrderNo(orderNo?: string | null) {
  return normalizePositionSide(orderNo || null);
}

function sideFromBreakdown(breakdown?: Record<string, unknown> | null) {
  if (!breakdown || typeof breakdown !== "object") return null;
  const details = breakdown.details;
  if (details && typeof details === "object" && (details as { side?: string }).side) {
    return normalizePositionSide(String((details as { side?: string }).side));
  }
  if (breakdown.side) return normalizePositionSide(String(breakdown.side));
  return null;
}

export function inferAlertDirection(
  alertType: string | null | undefined,
  opts?: {
    side?: string | null;
    tradeOrderNo?: string | null;
    scoreBreakdown?: Record<string, unknown> | null;
  },
): AlertDirection | null {
  const at = (alertType || "").trim().toUpperCase();
  const pos =
    normalizePositionSide(opts?.side) ||
    sideFromBreakdown(opts?.scoreBreakdown) ||
    sideFromOrderNo(opts?.tradeOrderNo);

  if (at && isExitType(at)) {
    if (pos === "SHORT") return "EXIT_SHORT";
    if (pos === "LONG") return "EXIT_LONG";
    if (at.startsWith("SELL_")) return "EXIT_LONG";
    return null;
  }

  if (!at) return null;
  if (LONG_EXACT.has(at) || at.startsWith("UPBIT_")) return "LONG";
  if (SHORT_EXACT.has(at) || at.startsWith("SHORT_")) return "SHORT";
  if (at.startsWith("PUMP_") || at === "RESONANCE") return "LONG";
  if (at.includes("LONG")) return "LONG";
  if (at.includes("SHORT")) return "SHORT";
  if (at.startsWith("SELL")) return "EXIT_LONG";
  return null;
}

export function directionLabelZh(direction: string | null | undefined) {
  switch ((direction || "").toUpperCase()) {
    case "LONG":
      return "多";
    case "SHORT":
      return "空";
    case "EXIT_LONG":
      return "平多";
    case "EXIT_SHORT":
      return "平空";
    default:
      return "—";
  }
}

export function directionClass(direction: string | null | undefined) {
  switch ((direction || "").toUpperCase()) {
    case "LONG":
      return "text-bn-green";
    case "SHORT":
      return "text-bn-red";
    case "EXIT_LONG":
      return "text-bn-muted";
    case "EXIT_SHORT":
      return "text-bn-muted";
    default:
      return "text-bn-muted";
  }
}

/** 优先用 API 字段，缺失时按类型 / 明细回推 */
export function alertDirectionOf(alert: {
  direction?: string | null;
  direction_label?: string | null;
  alert_type?: string | null;
  trade_order_no?: string | null;
  score_breakdown?: Record<string, unknown> | null;
}) {
  const fromApi = (alert.direction || "").toUpperCase();
  const known = ["LONG", "SHORT", "EXIT_LONG", "EXIT_SHORT"];
  const direction = (
    known.includes(fromApi)
      ? (fromApi as AlertDirection)
      : inferAlertDirection(alert.alert_type, {
          tradeOrderNo: alert.trade_order_no,
          scoreBreakdown: alert.score_breakdown,
        })
  );
  const apiLabel = (alert.direction_label || "").trim();
  const label =
    apiLabel && apiLabel !== "—" && apiLabel !== "平"
      ? apiLabel
      : directionLabelZh(direction);
  return { direction, label };
}
