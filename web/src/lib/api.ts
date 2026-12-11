// 浏览器走同源 /api/*（Next.js 代理到 api 容器）

const AUTH_COOKIE = "dashboard_auth";
const AUTH_STORAGE_KEY = "auth_header";

export function getAuthHeader(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const fromSession = sessionStorage.getItem(AUTH_STORAGE_KEY);
    if (fromSession) return fromSession;
    const fromLocal = localStorage.getItem(AUTH_STORAGE_KEY);
    if (fromLocal) {
      sessionStorage.setItem(AUTH_STORAGE_KEY, fromLocal);
      return fromLocal;
    }
  } catch {
    /* private mode / blocked storage */
  }
  return null;
}

function basicAuthHeader(username: string, password: string): string {
  const raw = `${username}:${password}`;
  const bytes = new TextEncoder().encode(raw);
  let binary = "";
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return `Basic ${btoa(binary)}`;
}

function setAuthCookie(token: string) {
  const secure =
    typeof window !== "undefined" && window.location.protocol === "https:"
      ? "; Secure"
      : "";
  document.cookie = `${AUTH_COOKIE}=${encodeURIComponent(token)}; path=/; max-age=86400; SameSite=Lax${secure}`;
}

function clearAuthCookie() {
  const secure =
    typeof window !== "undefined" && window.location.protocol === "https:"
      ? "; Secure"
      : "";
  document.cookie = `${AUTH_COOKIE}=; path=/; max-age=0; SameSite=Lax${secure}`;
}

function persistAuthHeader(header: string) {
  try {
    sessionStorage.setItem(AUTH_STORAGE_KEY, header);
    localStorage.setItem(AUTH_STORAGE_KEY, header);
  } catch {
    /* ignore */
  }
}

function readAuthCookieToken(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(/(?:^|;\s*)dashboard_auth=([^;]+)/);
  if (!match?.[1]) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

/** Restore Authorization from cookie / localStorage into sessionStorage. */
export function hydrateAuthFromStorage(): boolean {
  if (typeof window === "undefined") return false;
  const existing = getAuthHeader();
  if (existing) {
    // Keep middleware cookie in sync with storage (e.g. after localStorage restore).
    const token = existing.replace(/^Basic /, "");
    if (token && !readAuthCookieToken()) {
      setAuthCookie(token);
    }
    return true;
  }
  const cookieToken = readAuthCookieToken();
  if (cookieToken) {
    persistAuthHeader(`Basic ${cookieToken}`);
    return true;
  }
  return false;
}

export function setAuth(username: string, password: string) {
  const header = basicAuthHeader(username, password);
  persistAuthHeader(header);
  setAuthCookie(header.replace(/^Basic /, ""));
}

export function clearAuth() {
  try {
    sessionStorage.removeItem(AUTH_STORAGE_KEY);
    localStorage.removeItem(AUTH_STORAGE_KEY);
  } catch {
    /* ignore */
  }
  clearAuthCookie();
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("auth:logout"));
  }
}

export function isAuthed(): boolean {
  return !!getAuthHeader();
}

function apiBase(): string {
  // 浏览器：同源代理；SSR 兜底直连内网
  if (typeof window !== "undefined") return "";
  return process.env.API_INTERNAL_URL || "http://api:8000";
}

export async function verifyLogin(username: string, password: string): Promise<void> {
  const authorization = basicAuthHeader(username, password);
  const res = await fetch(`${apiBase()}/api/auth/verify`, {
    method: "POST",
    headers: { Authorization: authorization },
  });
  if (!res.ok) {
    let message = "用户名或密码错误";
    try {
      const body = await res.json();
      if (body.detail && body.detail !== "Invalid credentials") {
        message = String(body.detail);
      }
    } catch {
      /* ignore */
    }
    throw new Error(message);
  }
  persistAuthHeader(authorization);
  setAuthCookie(authorization.replace(/^Basic /, ""));
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const auth = getAuthHeader();
  const res = await fetch(`${apiBase()}${path}`, {
    ...init,
    headers: {
      ...(init?.headers || {}),
      ...(auth ? { Authorization: auth } : {}),
    },
  });
  if (res.status === 401) {
    // Only wipe credentials when we actually sent them — unauthenticated
    // races (e.g. VenueProvider before hydrate) must not log the user out.
    if (auth) {
      clearAuth();
    }
    throw new ApiError("Unauthorized", 401);
  }
  if (!res.ok) {
    const text = await res.text();
    throw new ApiError(text || `HTTP ${res.status}`, res.status);
  }
  return res.json();
}

export async function apiFetchSafe<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    return await apiFetch<T>(path, init);
  } catch (err) {
    if (err instanceof TypeError) {
      throw new Error("无法连接后端 API，请确认 monitor 容器已启动（docker compose ps）");
    }
    throw err;
  }
}

export function wsAlertsUrl(): string {
  const auth = getAuthHeader();
  const token = auth?.replace(/^Basic /, "") || "";
  if (typeof window === "undefined") return "";

  // HTTPS 标准端口：同源 wss（nginx 反代 /ws/ → api:8000）
  // 直连 :3000 开发时：仍可用 NEXT_PUBLIC_WS_PORT（默认 8000）
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const pagePort = window.location.port;
  const configuredPort = (process.env.NEXT_PUBLIC_WS_PORT || "").trim();
  const sameOrigin =
    configuredPort === "" ||
    configuredPort === "same" ||
    !pagePort ||
    pagePort === "443" ||
    pagePort === "80";
  const host = sameOrigin
    ? window.location.host
    : `${window.location.hostname}:${configuredPort || "8000"}`;
  return `${proto}//${host}/ws/alerts?auth=${encodeURIComponent(token)}`;
}

export const API_BASE = apiBase();
