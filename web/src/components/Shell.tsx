"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  ApiError,
  apiFetchSafe,
  clearAuth,
  hydrateAuthFromStorage,
  isAuthed,
} from "@/lib/api";
import { useEffect, useRef, useState } from "react";
import { VenueProvider } from "@/context/VenueContext";
import VenueSelector from "@/components/VenueSelector";

export const BREAKER_REFRESH_EVENT = "circuit-breaker:refresh";

const nav = [
  { href: "/", label: "总览" },
  { href: "/market", label: "行情" },
  { href: "/alerts", label: "告警" },
  { href: "/positions", label: "持仓" },
  { href: "/trades", label: "交易" },
  { href: "/reports", label: "报表" },
  { href: "/strategy", label: "策略" },
  { href: "/strategy-analysis", label: "策略分析" },
  { href: "/labels", label: "打标" },
  { href: "/backtest", label: "回测" },
];

function navActive(pathname: string, href: string) {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

function MainSkeleton() {
  return (
    <div className="animate-pulse space-y-6">
      <div className="flex items-end justify-between">
        <div className="space-y-2">
          <div className="h-8 w-24 rounded bg-bn-panel" />
          <div className="h-4 w-48 max-w-[70vw] rounded bg-bn-bg" />
        </div>
        <div className="h-8 w-20 rounded-full bg-bn-panel" />
      </div>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="card h-40 bg-bn-panel/50 sm:col-span-2" />
        <div className="card h-40 bg-bn-panel/50" />
        <div className="card h-40 bg-bn-panel/50" />
      </div>
    </div>
  );
}

function AppHeader({
  pathname,
  onLogout,
}: {
  pathname: string;
  onLogout: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [modeBadge, setModeBadge] = useState<{
    label: string;
    mode: string;
    live: boolean;
  } | null>(null);

  const [breaker, setBreaker] = useState<{
    tripped: boolean;
    kind: string | null;
    reason: string;
  } | null>(null);
  const manualPause = breaker?.kind === "manual";

  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      hydrateAuthFromStorage();
      if (!isAuthed()) return;
      apiFetchSafe<{ tripped: boolean; kind: string | null; reason: string }>(
        "/api/risk/circuit-breaker"
      )
        .then((res) => {
          if (!cancelled) setBreaker(res);
        })
        .catch(() => {});
    };
    load();
    const t = setInterval(load, 60_000);
    window.addEventListener(BREAKER_REFRESH_EVENT, load);
    return () => {
      cancelled = true;
      clearInterval(t);
      window.removeEventListener(BREAKER_REFRESH_EVENT, load);
    };
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      // /api/health is public; still hydrate so sibling authenticated
      // calls in this tree never race an empty sessionStorage.
      hydrateAuthFromStorage();
      apiFetchSafe<{ trading_mode?: string; trading_mode_label?: string }>("/api/health")
        .then((res) => {
          if (cancelled || !res.trading_mode_label) return;
          setModeBadge({
            label: res.trading_mode_label,
            mode: res.trading_mode || "",
            live: res.trading_mode === "live",
          });
        })
        .catch(() => {});
    };
    load();
    const t = setInterval(load, 60_000);
    return () => {
      cancelled = true;
      clearInterval(t);
    };
  }, []);

  return (
    <header className="sticky top-0 z-50 border-b border-bn-border bg-bn-bg/95 backdrop-blur pt-[env(safe-area-inset-top)]">
      <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-3 px-4">
        <div className="flex min-w-0 items-center gap-3 md:gap-8">
          <button
            type="button"
            className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md border border-bn-border text-bn-text xl:hidden"
            aria-label={menuOpen ? "关闭菜单" : "打开菜单"}
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((v) => !v)}
          >
            <span className="sr-only">菜单</span>
            {menuOpen ? (
              <span className="text-lg leading-none">×</span>
            ) : (
              <span className="flex w-4 flex-col gap-1" aria-hidden>
                <span className="h-0.5 w-full bg-current" />
                <span className="h-0.5 w-full bg-current" />
                <span className="h-0.5 w-full bg-current" />
              </span>
            )}
          </button>
          <Link href="/" className="flex min-w-0 items-center gap-2 font-semibold">
            <span className="inline-block h-2 w-2 shrink-0 rounded-full bg-bn-yellow shadow-[0_0_8px_#f0b90b]" />
            <span className="truncate text-bn-yellow">妖币监控</span>
            {modeBadge && (
              <span
                title={modeBadge.mode}
                className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium tracking-wide sm:text-xs ${
                  modeBadge.live
                    ? "bg-bn-red/15 text-bn-red ring-1 ring-bn-red/35"
                    : "bg-bn-yellow/15 text-bn-yellow ring-1 ring-bn-yellow/30"
                }`}
              >
                {modeBadge.label}
              </span>
            )}
          </Link>
          {breaker?.tripped && (
            <Link
              href="/strategy"
              title={breaker.reason}
              className="shrink-0 rounded bg-bn-red/15 px-1.5 py-0.5 text-[10px] font-medium text-bn-red ring-1 ring-bn-red/40 sm:text-xs"
            >
              {manualPause ? "已暂停开仓" : "熔断中"}
            </Link>
          )}
          <nav className="hidden gap-1 whitespace-nowrap xl:flex">
            {nav.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                className={`rounded px-3 py-1.5 text-sm transition ${
                  navActive(pathname, item.href)
                    ? "bg-bn-panel text-bn-yellow"
                    : "text-bn-muted hover:text-bn-text"
                }`}
              >
                {item.label}
              </Link>
            ))}
          </nav>
        </div>
        <div className="flex shrink-0 items-center gap-2 sm:gap-3">
          <VenueSelector />
          <button
            type="button"
            onClick={onLogout}
            className="px-2 py-2 text-sm text-bn-muted hover:text-bn-red"
          >
            退出
          </button>
        </div>
      </div>

      {breaker?.tripped && (
        <div className="border-t border-bn-red/30 bg-bn-red/10 px-4 py-1.5 text-center text-xs text-bn-red">
          {manualPause ? "暂停开仓" : "账户熔断"}：{breaker.reason}
        </div>
      )}

      {/* iPhone / 窄屏：横向可滑导航 */}
      <nav
        className="mobile-nav-scroll flex gap-2 overflow-x-auto px-4 pb-2 xl:hidden"
        aria-label="主导航"
      >
        {nav.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className={`shrink-0 rounded-full px-3.5 py-1.5 text-sm whitespace-nowrap ${
              navActive(pathname, item.href)
                ? "bg-bn-yellow/20 text-bn-yellow ring-1 ring-bn-yellow/40"
                : "bg-bn-panel text-bn-muted"
            }`}
          >
            {item.label}
          </Link>
        ))}
      </nav>

      {/* 抽屉菜单（补充入口） */}
      {menuOpen && (
        <div className="xl:hidden">
          <button
            type="button"
            className="fixed inset-0 z-40 bg-black/50"
            aria-label="关闭菜单遮罩"
            onClick={() => setMenuOpen(false)}
          />
          <div className="absolute left-0 right-0 z-50 border-b border-bn-border bg-bn-bg px-4 py-3 shadow-xl">
            <div className="grid grid-cols-2 gap-2">
              {nav.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => setMenuOpen(false)}
                  className={`rounded-lg px-3 py-3 text-center text-sm ${
                    navActive(pathname, item.href)
                      ? "bg-bn-yellow/15 text-bn-yellow"
                      : "bg-bn-panel text-bn-text"
                  }`}
                >
                  {item.label}
                </Link>
              ))}
            </div>
          </div>
        </div>
      )}
    </header>
  );
}

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const isLogin = pathname === "/login";
  const [authReady, setAuthReady] = useState(false);
  const verifiedRef = useRef(false);

  useEffect(() => {
    if (isLogin) {
      // Leaving the app shell; allow a fresh verify after next login.
      verifiedRef.current = false;
      setAuthReady(true);
      return;
    }

    // Already verified this session — keep navigating without re-auth.
    if (verifiedRef.current && isAuthed()) {
      setAuthReady(true);
      return;
    }

    let cancelled = false;
    setAuthReady(false);

    (async () => {
      hydrateAuthFromStorage();
      if (!isAuthed()) {
        router.replace("/login");
        return;
      }
      try {
        await apiFetchSafe("/api/auth/verify", { method: "POST" });
        if (cancelled) return;
        verifiedRef.current = true;
        setAuthReady(true);
      } catch (err) {
        if (cancelled) return;
        // Only force logout on real credential rejection. Network / 5xx
        // during navigation must not wipe a valid session.
        const unauthorized =
          err instanceof ApiError
            ? err.status === 401
            : err instanceof Error && err.message === "Unauthorized";
        if (unauthorized || !isAuthed()) {
          clearAuth();
          router.replace("/login");
          return;
        }
        // Soft-fail: keep stored credentials and let the page load.
        verifiedRef.current = true;
        setAuthReady(true);
      }
    })();

    return () => {
      cancelled = true;
    };
    // Intentionally omit pathname: re-verify on every click was logging users out
    // whenever /api/auth/verify blipped (502/timeout) mid-navigation.
  }, [isLogin, router]);

  useEffect(() => {
    const onLogout = () => {
      verifiedRef.current = false;
      if (!isLogin) {
        setAuthReady(false);
        router.replace("/login");
      }
    };
    window.addEventListener("auth:logout", onLogout);
    return () => window.removeEventListener("auth:logout", onLogout);
  }, [isLogin, router]);

  const logout = () => {
    verifiedRef.current = false;
    clearAuth();
    router.push("/login");
  };

  if (isLogin) return <>{children}</>;

  return (
    <VenueProvider>
      <div className="min-h-screen min-h-[100dvh]">
        <AppHeader pathname={pathname} onLogout={logout} />
        <main className="mx-auto max-w-7xl px-3 py-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] sm:px-4 sm:py-6">
          {authReady ? children : <MainSkeleton />}
        </main>
      </div>
    </VenueProvider>
  );
}
