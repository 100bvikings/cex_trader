"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { apiFetchSafe, hydrateAuthFromStorage, isAuthed } from "@/lib/api";
import {
  VENUE_ALL,
  VENUE_STORAGE_KEY,
  VenueDescriptor,
  VenuesListResponse,
  venueLabel,
} from "@/lib/venues";

type VenueContextValue = {
  venue: string;
  setVenue: (id: string) => void;
  venues: VenueDescriptor[];
  loading: boolean;
  current: VenueDescriptor | null;
  isAll: boolean;
  venueQuery: string;
};

const VenueContext = createContext<VenueContextValue | null>(null);

function readStoredVenue(): string {
  if (typeof window === "undefined") return VENUE_ALL;
  try {
    return localStorage.getItem(VENUE_STORAGE_KEY) || VENUE_ALL;
  } catch {
    return VENUE_ALL;
  }
}

export function VenueProvider({ children }: { children: React.ReactNode }) {
  const [venue, setVenueState] = useState<string>(VENUE_ALL);
  const [venues, setVenues] = useState<VenueDescriptor[]>([]);
  const [loading, setLoading] = useState(true);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    setVenueState(readStoredVenue());
    setHydrated(true);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      hydrateAuthFromStorage();
      if (!isAuthed()) {
        if (!cancelled) setLoading(false);
        return;
      }
      apiFetchSafe<VenuesListResponse>("/api/venues")
        .then((res) => {
          if (cancelled) return;
          setVenues(res.items || []);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    };
    load();
    const t = setInterval(load, 60_000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, []);

  const setVenue = useCallback((id: string) => {
    const next = id || VENUE_ALL;
    setVenueState(next);
    try {
      localStorage.setItem(VENUE_STORAGE_KEY, next);
    } catch {
      /* ignore */
    }
  }, []);

  // 若选中的所已从配置移除，回退到全部
  useEffect(() => {
    if (!hydrated || loading || venues.length === 0) return;
    if (venue === VENUE_ALL) return;
    if (!venues.some((v) => v.id === venue)) {
      setVenue(VENUE_ALL);
    }
  }, [hydrated, loading, venues, venue, setVenue]);

  const current = useMemo(
    () => venues.find((v) => v.id === venue) || null,
    [venues, venue],
  );

  const value = useMemo<VenueContextValue>(
    () => ({
      venue,
      setVenue,
      venues,
      loading,
      current,
      isAll: venue === VENUE_ALL,
      venueQuery: venue === VENUE_ALL ? "all" : venue,
    }),
    [venue, setVenue, venues, loading, current],
  );

  return <VenueContext.Provider value={value}>{children}</VenueContext.Provider>;
}

export function useVenue() {
  const ctx = useContext(VenueContext);
  if (!ctx) {
    throw new Error("useVenue must be used within VenueProvider");
  }
  return ctx;
}

/** 可选：不在 Provider 内时返回安全默认（登录页等） */
export function useVenueOptional(): VenueContextValue | null {
  return useContext(VenueContext);
}

export function useVenueTitle(): string {
  const ctx = useVenueOptional();
  if (!ctx) return "";
  if (ctx.isAll) return "全部交易所";
  return venueLabel(ctx.current) || ctx.venue;
}
