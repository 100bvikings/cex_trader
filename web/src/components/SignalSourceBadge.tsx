"use client";

import {
  inferSignalSource,
  signalSourceLabel,
  sourceBadgeClass,
} from "@/lib/signalSources";

export default function SignalSourceBadge({
  source,
  alertType,
  compact = false,
}: {
  source?: string | null;
  alertType?: string | null;
  compact?: boolean;
}) {
  const id = (source || "").trim() || inferSignalSource(alertType);
  const label = signalSourceLabel(id, alertType);
  return (
    <span
      className={`inline-flex items-center rounded px-1.5 py-0.5 font-medium ${
        compact ? "text-[10px]" : "text-xs"
      } ${sourceBadgeClass(id)}`}
      title={id}
    >
      {label}
    </span>
  );
}
