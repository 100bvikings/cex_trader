/** 与 core/alert_direction.py 对齐：告警建议方向（多 / 空 / 平） */

export type AlertDirection = "LONG" | "SHORT" | "EXIT";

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

export function inferAlertDirection(
  alertType: string | null | undefined,
  side?: string | null,
): AlertDirection | null {
  const at = (alertType || "").trim().toUpperCase();
  if (at && isExitType(at)) return "EXIT";

  if (side) {
    const s = String(side).trim().toUpperCase();
    if (s === "LONG" || s === "BUY") return "LONG";
    if (s === "SHORT") return "SHORT";
    if (s === "SELL") return "EXIT";
  }

  if (!at) return null;
  if (LONG_EXACT.has(at) || at.startsWith("UPBIT_")) return "LONG";
  if (SHORT_EXACT.has(at) || at.startsWith("SHORT_")) return "SHORT";
  if (at.startsWith("PUMP_") || at === "RESONANCE") return "LONG";
  if (at.includes("LONG")) return "LONG";
  if (at.includes("SHORT")) return "SHORT";
  if (at.startsWith("SELL")) return "EXIT";
  return null;
}

export function directionLabelZh(direction: string | null | undefined) {
  switch ((direction || "").toUpperCase()) {
    case "LONG":
      return "多";
    case "SHORT":
      return "空";
    case "EXIT":
      return "平";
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
    case "EXIT":
      return "text-bn-muted";
    default:
      return "text-bn-muted";
  }
}

/** 优先用 API 字段，缺失时按类型回推 */
export function alertDirectionOf(alert: {
  direction?: string | null;
  direction_label?: string | null;
  alert_type?: string | null;
}) {
  const direction =
    (alert.direction as AlertDirection | null | undefined) ||
    inferAlertDirection(alert.alert_type);
  const label =
    alert.direction_label && alert.direction_label !== "—"
      ? alert.direction_label
      : directionLabelZh(direction);
  return { direction, label };
}
