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
const BINANCE_ONLY = "binance";

const FALLBACK_BINANCE: VenueDescriptor = {
  id: BINANCE_ONLY,
  name: "Binance",
  name_zh: "币安",
  enabled: true,
  demo: false,
  primary: true,
  supports_spot: false,
  supports_futures: true,
};

export function VenueProvider({ children }: { children: React.ReactNode }) {
  const [venue, setVenueState] = useState<string>(BINANCE_ONLY);
  const [venues, setVenues] = useState<VenueDescriptor[]>([FALLBACK_BINANCE]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setVenueState(BINANCE_ONLY);
    try {
      localStorage.setItem(VENUE_STORAGE_KEY, BINANCE_ONLY);
    } catch {
      /* ignore */
    }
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
          const items = (res.items || []).filter((v) => v.id === BINANCE_ONLY);
          setVenues(items.length ? items : [FALLBACK_BINANCE]);
        })
        .catch(() => {
          if (!cancelled) setVenues([FALLBACK_BINANCE]);
        })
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

  const setVenue = useCallback((_id: string) => {
    setVenueState(BINANCE_ONLY);
    try {
      localStorage.setItem(VENUE_STORAGE_KEY, BINANCE_ONLY);
    } catch {
      /* ignore */
    }
  }, []);

  const current = useMemo(
    () => venues.find((v) => v.id === venue) || FALLBACK_BINANCE,
    [venues, venue],
  );

  const value = useMemo<VenueContextValue>(
    () => ({
      venue,
      setVenue,
      venues,
      loading,
      current,
      isAll: false,
      venueQuery: BINANCE_ONLY,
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
  return venueLabel(ctx.current) || "币安";
}
