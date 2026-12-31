/** 全站统一时区：北京时间 */
export const APP_TIMEZONE = "Asia/Shanghai";

const zhDateTimeBase: Intl.DateTimeFormatOptions = {
  timeZone: APP_TIMEZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
};

const zhShortTime: Intl.DateTimeFormatOptions = {
  timeZone: APP_TIMEZONE,
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
};

const zhDateOnly: Intl.DateTimeFormatOptions = {
  timeZone: APP_TIMEZONE,
  year: "numeric",
  month: "long",
  day: "numeric",
};

const zhMonthDay: Intl.DateTimeFormatOptions = {
  timeZone: APP_TIMEZONE,
  month: "numeric",
  day: "numeric",
};

function parseInstant(iso: string | number | Date): Date {
  if (iso instanceof Date) return iso;
  if (typeof iso === "number") return new Date(iso);
  return new Date(iso);
}

function isValidDate(d: Date) {
  return !Number.isNaN(d.getTime());
}

/** ISO / 时间戳 → 本地（北京时间）完整时间；空/非法返回 — */
export function fmtTime(iso: string | null | undefined) {
  if (iso == null || String(iso).trim() === "") return "—";
  const d = parseInstant(iso);
  if (!isValidDate(d)) return "—";
  return d.toLocaleString("zh-CN", zhDateTimeBase);
}

/** 短格式：月/日 时:分 */
export function fmtShortTime(iso: string) {
  return parseInstant(iso).toLocaleString("zh-CN", zhShortTime);
}

/** 日期 YYYY-MM-DD（北京时间），用于按日聚合 */
export function fmtDateKey(iso: string) {
  return parseInstant(iso).toLocaleDateString("en-CA", {
    timeZone: APP_TIMEZONE,
  });
}

/** 今天 YYYY-MM-DD（北京时间） */
export function shanghaiTodayKey() {
  return new Date().toLocaleDateString("en-CA", { timeZone: APP_TIMEZONE });
}

/** 图表 / Tooltip 日期 */
export function fmtDateLabel(iso: string) {
  const d = iso.length <= 10 ? parseInstant(`${iso}T12:00:00Z`) : parseInstant(iso);
  return d.toLocaleDateString("zh-CN", zhDateOnly);
}

/** 图表 / Tooltip 月-日 */
export function fmtMonthDay(iso: string) {
  return parseInstant(iso).toLocaleDateString("zh-CN", zhMonthDay);
}

/** lightweight-charts 时间轴格式化（UTC 秒 → 北京时间显示） */
export function chartTimeFormatter(time: number): string {
  return new Date(time * 1000).toLocaleString("zh-CN", zhShortTime);
}

export function chartLocalization() {
  return {
    locale: "zh-CN",
    timeFormatter: chartTimeFormatter,
    dateFormat: "yyyy-MM-dd",
  };
}

export function fmtUsd(n: number) {
  return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

/** 合约数量：避免 toPrecision 科学计数，保留足够有效位 */
export function fmtQty(n: number) {
  if (!Number.isFinite(n)) return "—";
  const abs = Math.abs(n);
  if (abs === 0) return "0";
  if (abs >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (abs >= 1) return n.toLocaleString(undefined, { maximumFractionDigits: 4 });
  if (abs >= 0.01) return n.toLocaleString(undefined, { maximumFractionDigits: 6 });
  return n.toFixed(8).replace(/\.?0+$/, "");
}

const CASH_SYMBOLS = new Set([
  "USDT",
  "USDT-M",
  "USDC",
  "USD",
  "FDUSD",
  "TUSD",
  "BUSD",
  "USDP",
  "DAI",
  "USD1",
  "USDE",
  "USDD",
]);

/** 现金/稳定币：总览不链到交易对页 */
export function isCashSymbol(symbol: string) {
  return CASH_SYMBOLS.has(symbol.toUpperCase());
}

/** 页面展示用：USDT 交易对去掉后缀，现金仍显示原名 */
export function displaySymbol(symbol: string) {
  const s = symbol.toUpperCase();
  if (isCashSymbol(s)) return s === "USDT-M" ? "USDT-M" : s;
  return s.replace(/USDT$/i, "");
}

/** API / 路由用：补全 USDT 后缀 */
export function tradingPair(symbol: string) {
  const s = symbol.toUpperCase();
  if (isCashSymbol(s)) return s;
  return s.endsWith("USDT") ? s : `${s}USDT`;
}

export function fmtPct(n: number) {
  const sign = n >= 0 ? "+" : "";
  return `${sign}${n.toFixed(2)}%`;
}

/** 带正负号的盈亏金额，固定两位小数 */
export function fmtSignedUsd(n: number) {
  const sign = n >= 0 ? "+" : "-";
  const abs = Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${sign}${abs}`;
}

export function fmtPrice(price: number) {
  if (price >= 1000) return price.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (price >= 1) return price.toFixed(4);
  if (price >= 0.01) return price.toFixed(6);
  return price.toPrecision(4);
}

export function fmtCap(v: number) {
  if (v >= 1_000_000_000) return `${(v / 1_000_000_000).toFixed(2)}B`;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(2)}K`;
  return v.toFixed(0);
}

export function alertAnchor(alertNo: string) {
  return `alert-${encodeURIComponent(alertNo)}`;
}

export function orderAnchor(orderNo: string) {
  return `order-${encodeURIComponent(orderNo)}`;
}

export function levelClass(level: string) {
  return `level-${level.toLowerCase()}`;
}

export function levelBg(level: string) {
  switch (level) {
    case "S":
      return "border-l-level-s bg-level-s/5";
    case "A":
      return "border-l-level-a bg-level-a/5";
    case "B":
      return "border-l-level-b bg-level-b/5";
    default:
      return "border-l-level-c bg-level-c/5";
  }
}
