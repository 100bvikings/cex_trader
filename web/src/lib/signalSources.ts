export type SignalSourceStatusCode = "ok" | "degraded" | "down" | "disabled" | "unknown";

export type SignalSourceChannel = {
  id: string;
  name_zh: string;
  status: SignalSourceStatusCode;
  detail?: string;
  last_ok_at?: string | null;
  last_error?: string | null;
};

export type SignalSourceStatus = {
  id: string;
  name: string;
  name_zh: string;
  short_zh: string;
  status: SignalSourceStatusCode;
  detail?: string;
  last_ok_at?: string | null;
  last_error?: string | null;
  channels?: SignalSourceChannel[];
  /** 该源告警是否跳过打分门禁、直接开仓 */
  force_open?: boolean;
  force_open_side?: string | null;
  force_open_label_zh?: string;
};

const LABELS: Record<string, { zh: string; short: string }> = {
  binance_market: { zh: "币安K线行情", short: "币安行情" },
  upbit_listing: { zh: "Upbit上币公告", short: "Upbit上币" },
};

export function signalSourceLabel(
  sourceId?: string | null,
  fallbackType?: string | null,
): string {
  const id = (sourceId || "").trim() || inferSignalSource(fallbackType);
  return LABELS[id]?.short || LABELS[id]?.zh || id || "未知";
}

export function signalSourceFullLabel(
  sourceId?: string | null,
  fallbackType?: string | null,
): string {
  const id = (sourceId || "").trim() || inferSignalSource(fallbackType);
  return LABELS[id]?.zh || id || "未知信号源";
}

export function inferSignalSource(alertType?: string | null): string {
  const at = (alertType || "").toUpperCase();
  if (at === "UPBIT_LISTING" || at.startsWith("UPBIT_")) return "upbit_listing";
  return "binance_market";
}

export function statusLabelZh(status: SignalSourceStatusCode): string {
  switch (status) {
    case "ok":
      return "正常";
    case "degraded":
      return "降级";
    case "down":
      return "异常";
    case "disabled":
      return "关闭";
    default:
      return "未知";
  }
}

export function statusDotClass(status: SignalSourceStatusCode): string {
  switch (status) {
    case "ok":
      return "bg-bn-green shadow-[0_0_6px_#0ecb81]";
    case "degraded":
      return "bg-bn-yellow shadow-[0_0_6px_#f0b90b]";
    case "down":
      return "bg-bn-red shadow-[0_0_6px_#f6465d]";
    case "disabled":
      return "bg-bn-muted";
    default:
      return "bg-bn-muted/70";
  }
}

export function statusTextClass(status: SignalSourceStatusCode): string {
  switch (status) {
    case "ok":
      return "text-bn-green";
    case "degraded":
      return "text-bn-yellow";
    case "down":
      return "text-bn-red";
    default:
      return "text-bn-muted";
  }
}

export function sourceBadgeClass(sourceId?: string | null): string {
  const id = (sourceId || "").trim();
  if (id === "upbit_listing") {
    return "bg-sky-500/15 text-sky-300";
  }
  return "bg-bn-yellow/10 text-bn-yellow";
}
