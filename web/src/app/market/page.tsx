import MarketClient from "./MarketClient";
import type { MarketQuote } from "@/app/market/types";
import { serverApiFetch } from "@/lib/serverApi";

type QuotesPage = {
  items: MarketQuote[];
  total: number;
  limit: number;
  offset: number;
};

export default async function MarketPage() {
  const [initialHot, initialPage] = await Promise.all([
    serverApiFetch<MarketQuote[]>("/api/market/hot?limit=40"),
    serverApiFetch<QuotesPage>(
      "/api/market/quotes?market=usdt_m&tab=all&order_by=change_5m_pct&order_dir=desc&limit=10&offset=0"
    ),
  ]);
  return <MarketClient initialHot={initialHot ?? undefined} initialPage={initialPage} />;
}
