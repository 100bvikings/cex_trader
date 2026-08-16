export type MarketQuote = {
  symbol: string;
  market: string;
  price: number;
  change_1m_pct: number;
  change_1h_pct: number;
  change_5m_pct: number;
  change_24h_pct: number;
  quote_volume_24h: number;
  market_cap_usdt?: number | null;
  ath_price?: number | null;
  atl_price?: number | null;
  from_ath_pct?: number | null;
  updated_at: string;
};

export type SortKey =
  | "symbol"
  | "price"
  | "market_cap_usdt"
  | "atl_price"
  | "ath_price"
  | "from_ath_pct"
  | "change_1m_pct"
  | "change_1h_pct"
  | "change_5m_pct"
  | "change_24h_pct"
  | "quote_volume_24h"
  | "updated_at";

export type SortDir = "asc" | "desc";
