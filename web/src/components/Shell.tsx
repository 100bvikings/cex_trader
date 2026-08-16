"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { apiFetchSafe, clearAuth, isAuthed } from "@/lib/api";
import { useEffect, useState } from "react";

const nav = [
  { href: "/", label: "总览" },
  { href: "/market", label: "行情" },
  { href: "/alerts", label: "告警" },
  { href: "/positions", label: "持仓" },
  { href: "/trades", label: "交易" },
  { href: "/reports", label: "报表" },
  { href: "/strategy", label: "策略说明" },
];

export default function Shell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const isLogin = pathname === "/login";
  const [authReady, setAuthReady] = useState(false);

  useEffect(() => {
    if (isLogin) {
      setAuthReady(true);
      return;
    }

    let cancelled = false;
    setAuthReady(false);

    (async () => {
      if (!isAuthed()) {
        router.replace("/login");
        return;
      }
      try {
        await apiFetchSafe("/api/auth/verify", { method: "POST" });
        if (!cancelled) setAuthReady(true);
      } catch {
        clearAuth();
        if (!cancelled) router.replace("/login");
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [isLogin, pathname, router]);

  useEffect(() => {
    const onLogout = () => {
      if (!isLogin) {
        setAuthReady(false);
        router.replace("/login");
      }
    };
    window.addEventListener("auth:logout", onLogout);
    return () => window.removeEventListener("auth:logout", onLogout);
  }, [isLogin, router]);

  if (isLogin) return <>{children}</>;

  if (!authReady) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-bn-muted">
        加载中…
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-50 border-b border-bn-border bg-bn-bg/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-7xl items-center justify-between px-4">
          <div className="flex items-center gap-8">
            <Link href="/" className="flex items-center gap-2 font-semibold">
              <span className="inline-block h-2 w-2 rounded-full bg-bn-yellow shadow-[0_0_8px_#f0b90b]" />
              <span className="text-bn-yellow">妖币监控</span>
            </Link>
            <nav className="hidden gap-1 md:flex">
              {nav.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`rounded px-3 py-1.5 text-sm transition ${
                    pathname === item.href
                      ? "bg-bn-panel text-bn-yellow"
                      : "text-bn-muted hover:text-bn-text"
                  }`}
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>
          <button
            onClick={() => {
              clearAuth();
              router.push("/login");
            }}
            className="text-sm text-bn-muted hover:text-bn-red"
          >
            退出
          </button>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6">{children}</main>
    </div>
  );
}
