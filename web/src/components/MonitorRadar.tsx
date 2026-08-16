"use client";

export default function MonitorRadar({ connected }: { connected: boolean }) {
  return (
    <div
      className="flex items-center gap-2"
      title={connected ? "WebSocket 已连接 · 持续监控中" : "WebSocket 断开 · 重连中"}
    >
      <div
        className={`monitor-radar relative h-8 w-8 shrink-0 rounded-full border ${
          connected ? "border-bn-green/40" : "border-bn-red/40"
        }`}
        aria-hidden
      >
        <span className="monitor-radar-ring monitor-radar-ring-1" />
        <span className="monitor-radar-ring monitor-radar-ring-2" />
        <span
          className={`monitor-radar-sweep ${connected ? "monitor-radar-sweep--live" : "monitor-radar-sweep--off"}`}
        />
        <span
          className={`absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full ${
            connected ? "bg-bn-green shadow-[0_0_6px_#0ecb81]" : "bg-bn-red"
          }`}
        />
      </div>
      <span className={`text-xs ${connected ? "text-bn-green" : "text-bn-red"}`}>Live</span>
    </div>
  );
}
