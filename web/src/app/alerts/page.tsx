"use client";

import { useEffect, useMemo, useState } from "react";
import AlertList from "@/components/AlertList";
import { AlertItem } from "@/components/AlertCard";
import ListPagination, { Paginated, PageSize } from "@/components/ListPagination";
import { useAlertWs } from "@/hooks/useAlertWs";
import { useVenue, useVenueTitle } from "@/context/VenueContext";
import { apiFetch } from "@/lib/api";

function mergeAlerts(api: AlertItem[], live: AlertItem[]): AlertItem[] {
  const map = new Map<string, AlertItem>();
  for (const a of [...live, ...api]) {
    const key = a.id != null ? String(a.id) : a.alert_no ?? a.signal_time;
    map.set(key, a);
  }
  return Array.from(map.values()).sort(
    (x, y) => new Date(y.signal_time).getTime() - new Date(x.signal_time).getTime()
  );
}

export default function AlertsPage() {
  const { alerts: liveAlerts } = useAlertWs();
  const { venue, venueQuery, isAll } = useVenue();
  const venueTitle = useVenueTitle();
  const [history, setHistory] = useState<AlertItem[]>([]);
  const [total, setTotal] = useState(0);
  const [level, setLevel] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(10);

  useEffect(() => {
    setPage(1);
  }, [level, pageSize, venueQuery]);

  useEffect(() => {
    const offset = (page - 1) * pageSize;
    const params = new URLSearchParams({
      limit: String(pageSize),
      offset: String(offset),
      venue: venueQuery,
    });
    if (level) params.set("level", level);
    const load = () =>
      apiFetch<Paginated<AlertItem>>(`/api/alerts?${params}`).then((res) => {
        setHistory(res.items);
        setTotal(res.total);
      });
    load();
    const t = setInterval(load, 15000);
    return () => clearInterval(t);
  }, [level, page, pageSize, venueQuery]);

  const alerts = useMemo(() => {
    const liveScoped = isAll
      ? liveAlerts
      : liveAlerts.filter((a) => (a.exchange || "binance") === venue);
    const merged = page === 1 ? mergeAlerts(history, liveScoped) : history;
    return level ? merged.filter((a) => a.alert_level === level) : merged;
  }, [history, liveAlerts, page, level, isAll, venue]);

  useEffect(() => {
    if (!alerts.length || typeof window === "undefined") return;
    const hash = window.location.hash.slice(1);
    if (!hash.startsWith("alert-")) return;
    const el = document.getElementById(hash);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
    el?.classList.add("ring-1", "ring-bn-yellow");
  }, [alerts]);

  return (
    <div className="space-y-4 sm:space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between sm:gap-4">
        <div>
          <h1 className="text-xl font-semibold sm:text-2xl">告警</h1>
          <p className="mt-1 text-sm text-bn-muted">
            {venueTitle} · 共 {total} 条 · 跨所聚合择优，开平仓绑定执行所
          </p>
        </div>
        <div className="flex gap-2">
          {["", "S", "A", "B"].map((l) => (
            <button
              key={l || "all"}
              type="button"
              onClick={() => setLevel(l)}
              className={`min-h-9 flex-1 rounded px-3 py-1.5 text-sm sm:flex-none ${
                level === l ? "bg-bn-yellow text-bn-bg" : "bg-bn-panel text-bn-muted"
              }`}
            >
              {l || "全部"}
            </button>
          ))}
        </div>
      </div>
      <div className="card overflow-hidden">
        <AlertList alerts={alerts} />
        <ListPagination
          page={page}
          pageSize={pageSize}
          total={total}
          onPageChange={setPage}
          onPageSizeChange={setPageSize}
        />
      </div>
    </div>
  );
}
