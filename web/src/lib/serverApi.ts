import { cookies } from "next/headers";

export async function serverApiFetch<T>(
  path: string,
  options?: { timeoutMs?: number },
): Promise<T | null> {
  const timeoutMs = options?.timeoutMs ?? 4000;
  const jar = await cookies();
  const token = jar.get("dashboard_auth")?.value;
  if (!token) return null;
  const base = process.env.API_INTERNAL_URL || "http://api:8000";
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}${path}`, {
      headers: { Authorization: `Basic ${decodeURIComponent(token)}` },
      cache: "no-store",
      signal: ctrl.signal,
    });
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
