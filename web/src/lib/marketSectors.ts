import type { MarketQuote } from "@/app/market/types";

export type MarketTabId =
  | "all"
  | "small_cap"
  | "mainstream"
  | "meme"
  | "ai"
  | "stock"
  | "hot"
  | "active";

export const CAP_SMALL_USD = 100_000_000;
export const CAP_MAINSTREAM_USD = 1_000_000_000;
export const ACTIVE_TOP_N = 120;
export const HOT_MIN_24H_PCT = 5;

export const MARKET_TABS: { id: MarketTabId; label: string; desc: string }[] = [
  { id: "all", label: "全部", desc: "币安 USDT-M 合约全部" },
  { id: "small_cap", label: "小市值", desc: "市值 < 1 亿美元" },
  { id: "mainstream", label: "主流", desc: "市值 ≥ 10 亿美元" },
  { id: "meme", label: "Meme", desc: "Meme / 社区叙事类" },
  { id: "ai", label: "AI", desc: "AI / Agent / 算力相关" },
  { id: "stock", label: "股票", desc: "TradFi 股票/ETF 永续" },
  { id: "hot", label: "热门", desc: "24h 涨幅 ≥ 5%" },
  { id: "active", label: "活跃", desc: "24h 成交额 Top 120" },
];

const MEME_SYMBOLS = new Set([
  "DOGE",
  "SHIB",
  "PEPE",
  "FLOKI",
  "BONK",
  "WIF",
  "MEME",
  "1000SATS",
  "NEIRO",
  "BOME",
  "PEOPLE",
  "LUNC",
  "1000CHEEMS",
  "1000WHY",
  "TURBO",
  "MYRO",
  "DOGS",
  "HMSTR",
  "PENGU",
  "TRUMP",
  "MELANIA",
  "ANIME",
  "BANANA",
  "SUNDOG",
  "ACT",
  "PNUT",
  "GOAT",
  "MOODENG",
  "NEIROETH",
  "BABYDOGE",
  "WIN",
  "BTT",
  "LADYS",
  "SATS",
  "RATS",
  "COQ",
  "WEN",
  "SLERF",
  "BODEN",
  "POPCAT",
  "MEW",
  "CATI",
  "NOT",
  "DOLO",
]);

const AI_SYMBOLS = new Set([
  "FET",
  "AGIX",
  "OCEAN",
  "RENDER",
  "RNDR",
  "TAO",
  "WLD",
  "ARKM",
  "AI",
  "NFP",
  "PHB",
  "VIRTUAL",
  "AIOZ",
  "GLM",
  "GRT",
  "NMR",
  "CTXC",
  "IQ",
  "PAAL",
  "OLAS",
  "CGPT",
  "AKT",
  "IO",
  "ATH",
  "SPEC",
  "LPT",
  "ROSE",
  "DATA",
  "NKN",
  "MDT",
  "XAI",
  "AI16Z",
  "GRASS",
  "KAITO",
  "ZEREBRO",
]);

const MEME_KEYWORDS = [
  "DOGE",
  "SHIB",
  "PEPE",
  "FLOKI",
  "BONK",
  "WIF",
  "MEME",
  "INU",
  "ELON",
  "TRUMP",
  "MOON",
  "WOJAK",
  "NEIRO",
  "BOME",
  "CHEEMS",
  "HAMSTER",
  "PENGU",
  "CAT",
  "FROG",
  "PUMP",
];

const AI_KEYWORDS = [
  "AI",
  "GPT",
  "AGENT",
  "FET",
  "TAO",
  "RENDER",
  "NEURAL",
  "DEEP",
  "BOT",
  "LLM",
  "COMPUTE",
  "AGIX",
  "VIRTUAL",
  "CGPT",
];

function baseSymbol(symbol: string) {
  return symbol.toUpperCase().replace(/USDT$/, "");
}

function matchesKeywords(base: string, keywords: string[]) {
  return keywords.some(
    (kw) => base === kw || base.startsWith(kw) || base.endsWith(kw) || base.includes(kw)
  );
}

export function isMemeSymbol(symbol: string) {
  const base = baseSymbol(symbol);
  return MEME_SYMBOLS.has(base) || matchesKeywords(base, MEME_KEYWORDS);
}

export function isAiSymbol(symbol: string) {
  const base = baseSymbol(symbol);
  if (MEME_SYMBOLS.has(base)) return false;
  return AI_SYMBOLS.has(base) || matchesKeywords(base, AI_KEYWORDS);
}

/** 与后端 SEED_STOCK_PERPS 对齐的常见 TradFi 股票/ETF（客户端辅助；权威过滤在 API）。 */
const STOCK_SYMBOLS = new Set([
  "AAPL",
  "MSFT",
  "NVDA",
  "TSLA",
  "META",
  "AMZN",
  "GOOGL",
  "NFLX",
  "AMD",
  "INTC",
  "COIN",
  "HOOD",
  "MSTR",
  "ARM",
  "PLTR",
  "BABA",
  "SPY",
  "QQQ",
  "TSM",
  "AVGO",
  "ORCL",
  "DIS",
  "UBER",
  "JPM",
  "V",
  "WMT",
  "COST",
  "CRM",
  "ADBE",
  "CSCO",
  "QCOM",
  "MU",
  "SMCI",
  "SOFI",
  "RIVN",
  "RDDT",
  "IBIT",
  "IWM",
  "TQQQ",
  "SQQQ",
]);

export function isStockSymbol(symbol: string) {
  const base = baseSymbol(symbol);
  if (STOCK_SYMBOLS.has(base)) return true;
  // 后端权威；前端仅作常见名单提示，未知股票仍由 API tab=stock 返回
  return false;
}

export function filterQuotesByTab(quotes: MarketQuote[], tab: MarketTabId): MarketQuote[] {
  switch (tab) {
    case "all":
      return quotes;
    case "small_cap":
      return quotes.filter(
        (q) => q.market_cap_usdt != null && q.market_cap_usdt > 0 && q.market_cap_usdt < CAP_SMALL_USD
      );
    case "mainstream":
      return quotes.filter((q) => q.market_cap_usdt != null && q.market_cap_usdt >= CAP_MAINSTREAM_USD);
    case "meme":
      return quotes.filter((q) => isMemeSymbol(q.symbol));
    case "ai":
      return quotes.filter((q) => isAiSymbol(q.symbol));
    case "stock":
      return quotes.filter((q) => isStockSymbol(q.symbol));
    case "hot":
      return quotes.filter((q) => (q.change_24h_pct ?? 0) >= HOT_MIN_24H_PCT);
    case "active": {
      const topSymbols = new Set(
        [...quotes]
          .sort((a, b) => b.quote_volume_24h - a.quote_volume_24h)
          .slice(0, ACTIVE_TOP_N)
          .map((q) => q.symbol)
      );
      return quotes.filter((q) => topSymbols.has(q.symbol));
    }
    default:
      return quotes;
  }
}

export function defaultSortForTab(
  tab: MarketTabId
): {
  key: "change_5m_pct" | "change_24h_pct" | "quote_volume_24h" | "market_cap_usdt";
  dir: "asc" | "desc";
} {
  switch (tab) {
    case "small_cap":
    case "mainstream":
      return { key: "market_cap_usdt", dir: "desc" };
    case "active":
      return { key: "quote_volume_24h", dir: "desc" };
    case "hot":
      return { key: "change_24h_pct", dir: "desc" };
    default:
      return { key: "change_5m_pct", dir: "desc" };
  }
}

export function tabMeta(tab: MarketTabId) {
  return MARKET_TABS.find((t) => t.id === tab) ?? MARKET_TABS[0];
}
