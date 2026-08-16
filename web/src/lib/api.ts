// 浏览器走同源 /api/*（Next.js 代理到 monitor）；不再直连 :8000

export function getAuthHeader(): string | null {
  if (typeof window === "undefined") return null;
  return sessionStorage.getItem("auth_header");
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

export function setAuth(username: string, password: string) {
  sessionStorage.setItem("auth_header", basicAuthHeader(username, password));
}

export function clearAuth() {
  sessionStorage.removeItem("auth_header");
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
  return process.env.API_INTERNAL_URL || "http://monitor:8000";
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
  sessionStorage.setItem("auth_header", authorization);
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
    clearAuth();
    throw new Error("Unauthorized");
  }
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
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

  // WebSocket 仍直连 API 端口（与 Dashboard 同 hostname）
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const port = process.env.NEXT_PUBLIC_WS_PORT || "8000";
  const host = `${window.location.hostname}:${port}`;
  return `${proto}//${host}/ws/alerts?auth=${encodeURIComponent(token)}`;
}

export const API_BASE = apiBase();
