"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  apiFetchSafe,
  clearAuth,
  hydrateAuthFromStorage,
  isAuthed,
  verifyLogin,
} from "@/lib/api";

function safeFromPath(from: string | null): string {
  if (from && from.startsWith("/") && !from.startsWith("//")) return from;
  return "/";
}

function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  // If storage still has credentials (e.g. middleware missed cookie), resume session.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      hydrateAuthFromStorage();
      if (!isAuthed()) return;
      try {
        await apiFetchSafe("/api/auth/verify", { method: "POST" });
        if (cancelled) return;
        router.replace(safeFromPath(searchParams.get("from")));
      } catch {
        if (!cancelled) clearAuth();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [router, searchParams]);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await verifyLogin(username.trim(), password);
      router.replace(safeFromPath(searchParams.get("from")));
    } catch (err) {
      const msg = err instanceof Error ? err.message : "登录失败";
      setError(msg);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="card w-full max-w-md p-6 sm:p-8">
      <div className="mb-8 text-center">
        <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-bn-yellow/10">
          <span className="h-3 w-3 rounded-full bg-bn-yellow shadow-[0_0_12px_#f0b90b]" />
        </div>
        <h1 className="text-xl font-semibold text-bn-yellow">妖币监控</h1>
        <p className="mt-1 text-sm text-bn-muted">Dashboard 登录</p>
      </div>
      <form onSubmit={onSubmit} className="space-y-4">
        <div>
          <label className="mb-1 block text-xs text-bn-muted">用户名</label>
          <input
            className="min-h-11 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 text-base outline-none focus:border-bn-yellow sm:text-sm"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="username"
            required
          />
        </div>
        <div>
          <label className="mb-1 block text-xs text-bn-muted">密码</label>
          <input
            type="password"
            className="min-h-11 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 text-base outline-none focus:border-bn-yellow sm:text-sm"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            required
          />
        </div>
        {error && <p className="text-sm text-bn-red">{error}</p>}
        <button
          type="submit"
          disabled={loading}
          className="min-h-11 w-full rounded bg-bn-yellow py-2.5 text-sm font-semibold text-bn-bg transition hover:brightness-110 disabled:opacity-50"
        >
          {loading ? "验证中…" : "登录"}
        </button>
      </form>
      <p className="mt-6 text-center text-xs text-bn-muted">
        账号密码见 .env → DASHBOARD_USERNAME / DASHBOARD_PASSWORD
      </p>
    </div>
  );
}

export default function LoginPage() {
  return (
    <div className="flex min-h-screen min-h-[100dvh] items-center justify-center px-4 py-8 pt-[max(2rem,env(safe-area-inset-top))] pb-[max(2rem,env(safe-area-inset-bottom))]">
      <Suspense
        fallback={
          <div className="card w-full max-w-md p-6 text-center text-sm text-bn-muted sm:p-8">
            加载中…
          </div>
        }
      >
        <LoginForm />
      </Suspense>
    </div>
  );
}
