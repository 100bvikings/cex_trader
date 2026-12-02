/** 多交易所 venue 类型 — 与 /api/venues 对齐，页面勿硬编码所名。 */

export type VenueId = string;

export type VenueDescriptor = {
  id: VenueId;
  name: string;
  name_zh: string;
  enabled: boolean;
  demo: boolean;
  primary?: boolean;
  supports_spot?: boolean;
  supports_futures?: boolean;
  market_ready?: boolean;
  trading_ready?: boolean;
};

export type VenueBalanceRow = {
  asset: string;
  free: number;
  locked: number;
  total: number;
};

export type VenueAccount = VenueDescriptor & {
  exchange?: string;
  connected: boolean;
  error?: string | null;
  equity_usdt?: number | null;
  spot_usdt?: number | null;
  futures_usdt?: number | null;
  balances?: VenueBalanceRow[];
};

export type VenuesListResponse = {
  items: VenueDescriptor[];
  best_price?: boolean;
  preference?: string[];
};

export type VenuesBalancesResponse = {
  items: VenueAccount[];
  aggregate: {
    venues: number;
    connected: number;
    equity_usdt: number;
    spot_usdt: number;
    futures_usdt: number;
  };
  venue: string;
};

export const VENUE_ALL = "all";
export const VENUE_STORAGE_KEY = "dashboard_venue";

export function venueLabel(v: VenueDescriptor | VenueAccount | null | undefined): string {
  if (!v) return "";
  return v.name_zh || v.name || v.id;
}

export function venueShort(id: string): string {
  if (id === VENUE_ALL) return "全部";
  return id;
}
