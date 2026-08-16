"use client";

import { useEffect, useState, useCallback } from "react";
import { isAuthed, wsAlertsUrl } from "@/lib/api";
import type { AlertItem } from "@/components/AlertCard";

export function useAlertWs() {
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [connected, setConnected] = useState(false);

  const connect = useCallback(() => {
    if (!isAuthed()) return null;
    const url = wsAlertsUrl();
    if (!url.includes("auth=") || url.endsWith("auth=")) return null;

    const ws = new WebSocket(url);

    ws.onopen = () => setConnected(true);
    ws.onclose = () => {
      setConnected(false);
      if (isAuthed()) setTimeout(connect, 3000);
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "ping") return;
        if (msg.type === "alert" && msg.data) {
          setAlerts((prev) => [msg.data, ...prev].slice(0, 100));
        }
      } catch {
        /* ignore */
      }
    };
    return ws;
  }, []);

  useEffect(() => {
    const ws = connect();
    return () => ws?.close();
  }, [connect]);

  return { alerts, connected };
}
