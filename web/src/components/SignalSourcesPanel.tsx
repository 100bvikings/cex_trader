"use client";

import {
  SignalSourceStatus,
  statusDotClass,
  statusLabelZh,
  statusTextClass,
} from "@/lib/signalSources";

/**
 * 总览标题旁 Live 雷达下方的信号源状态条。
 * 横向芯片，后续加源自然换行，不抢主内容区。
 */
export default function SignalSourcesPanel({
  sources,
}: {
  sources: SignalSourceStatus[];
}) {
  const items =
    sources?.length > 0
      ? sources
      : ([
          {
            id: "binance_market",
            name: "binance_market",
            name_zh: "币安K线行情",
            short_zh: "币安行情",
            status: "unknown",
            detail: "等待监控心跳…",
          },
          {
            id: "upbit_listing",
            name: "upbit_listing",
            name_zh: "Upbit上币公告",
            short_zh: "Upbit上币",
            status: "unknown",
            detail: "等待监控心跳…",
          },
        ] as SignalSourceStatus[]);

  return (
    <div className="rounded-lg border border-bn-border/70 bg-bn-panel/40 px-3 py-2.5">
      <div className="mb-1.5 text-[11px] uppercase tracking-wide text-bn-muted">信号源</div>
      <div className="flex flex-wrap gap-2">
        {items.map((s) => {
          const title = [s.detail, s.last_error].filter(Boolean).join("\n");
          return (
            <div
              key={s.id}
              title={title}
              className="flex min-w-[9.5rem] flex-1 items-center gap-2 rounded-md border border-bn-border/60 bg-bn-bg/60 px-2.5 py-1.5 sm:flex-none"
            >
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${statusDotClass(s.status)}`}
                aria-hidden
              />
              <div className="min-w-0">
                <div className="flex flex-wrap items-baseline gap-1.5">
                  <span className="truncate text-xs font-medium text-bn-text">
                    {s.short_zh || s.name_zh}
                  </span>
                  <span className={`shrink-0 text-[11px] ${statusTextClass(s.status)}`}>
                    {statusLabelZh(s.status)}
                  </span>
                  <span
                    className={`shrink-0 rounded px-1 py-0.5 text-[10px] ${
                      s.force_open
                        ? "bg-bn-yellow/15 text-bn-yellow"
                        : "bg-bn-border/40 text-bn-muted"
                    }`}
                    title={
                      s.force_open
                        ? `告警后强制开${s.force_open_side || "LONG"}（跳过打分门禁）`
                        : "告警后按打分/开仓规则决定是否开仓"
                    }
                  >
                    {s.force_open_label_zh ||
                      (s.force_open ? `强制开${s.force_open_side || "LONG"}` : "条件开仓")}
                  </span>
                </div>
                {s.detail ? (
                  <div className="mt-0.5 truncate text-[10px] text-bn-muted">{s.detail}</div>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
