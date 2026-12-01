"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";
import { fmtTime } from "@/lib/format";

type FieldOption = { value: string; label: string };
type ConfigField = {
  key: string;
  label: string;
  type: "number" | "boolean" | "string" | "select";
  hint?: string;
  step?: number;
  min?: number;
  max?: number;
  options?: FieldOption[];
};
type ConfigGroup = {
  id: string;
  title: string;
  hint?: string;
  fields: ConfigField[];
};
type StrategyConfigPayload = {
  groups: ConfigGroup[];
  values: Record<string, unknown>;
  aggressive_mode: boolean;
  config_path: string;
  last_reload_at: string | null;
};

export function StrategyConfigEditor() {
  const [payload, setPayload] = useState<StrategyConfigPayload | null>(null);
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiFetch<StrategyConfigPayload>("/api/strategy/config");
      setPayload(data);
      setDraft(data.values);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const dirtyKeys = useMemo(() => {
    if (!payload) return [];
    return Object.keys(draft).filter((k) => {
      const a = draft[k];
      const b = payload.values[k];
      return JSON.stringify(a) !== JSON.stringify(b);
    });
  }, [draft, payload]);

  const setField = (key: string, value: unknown) => {
    setDraft((prev) => ({ ...prev, [key]: value }));
    setMessage(null);
  };

  const save = async () => {
    if (!payload || dirtyKeys.length === 0) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const res = await apiFetch<{
        ok: boolean;
        last_reload_at: string | null;
        values: Record<string, unknown>;
      }>("/api/strategy/config", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          updates: dirtyKeys.map((key) => ({ key, value: draft[key] })),
        }),
      });
      setPayload((p) =>
        p
          ? {
              ...p,
              values: res.values,
              last_reload_at: res.last_reload_at,
            }
          : p
      );
      setDraft(res.values);
      setMessage(`已保存 ${dirtyKeys.length} 项，配置已热加载（无需重启）`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const reset = () => {
    if (payload) setDraft(payload.values);
    setMessage(null);
    setError(null);
  };

  if (loading) {
    return <div className="card py-16 text-center text-bn-muted">加载配置…</div>;
  }

  if (error && !payload) {
    return (
      <div className="card border-bn-red/40 p-6 text-sm text-bn-red">
        {error}
        <button type="button" className="ml-4 text-bn-yellow underline" onClick={load}>
          重试
        </button>
      </div>
    );
  }

  if (!payload) return null;

  return (
    <div className="space-y-4 pb-20 md:pb-0">
      <div className="card space-y-3 p-4 text-sm">
        <div className="break-all text-bn-muted">
          配置文件：<code className="text-bn-text">{payload.config_path}</code>
          {payload.aggressive_mode && (
            <span className="ml-2 text-bn-yellow">· 妖币激进模式运行中</span>
          )}
          {payload.last_reload_at && (
            <span className="ml-2 whitespace-nowrap">· 上次热加载 {fmtTime(payload.last_reload_at)}</span>
          )}
        </div>
        <div className="hidden gap-2 md:flex md:justify-end">
          <button
            type="button"
            onClick={reset}
            disabled={dirtyKeys.length === 0 || saving}
            className="min-h-9 rounded border border-bn-border px-3 py-1.5 text-bn-muted hover:text-bn-text disabled:opacity-40"
          >
            撤销修改
          </button>
          <button
            type="button"
            onClick={save}
            disabled={dirtyKeys.length === 0 || saving}
            className="min-h-9 rounded bg-bn-yellow px-4 py-1.5 font-medium text-black disabled:opacity-40"
          >
            {saving ? "保存中…" : `保存 (${dirtyKeys.length})`}
          </button>
        </div>
      </div>

      {message && <div className="card border-bn-green/30 p-3 text-sm text-bn-green">{message}</div>}
      {error && <div className="card border-bn-red/30 p-3 text-sm text-bn-red">{error}</div>}

      <p className="text-sm text-bn-muted">
        修改会写入 config.yaml 并立即热加载到 monitor。本地手动编辑配置文件后，约 2 秒内也会自动生效。
      </p>

      {payload.groups.map((group) => (
        <div key={group.id} className="card p-4 sm:p-5">
          <h2 className="font-medium">{group.title}</h2>
          {group.hint && <p className="mt-1 text-xs text-bn-muted">{group.hint}</p>}
          <dl className="mt-4 divide-y divide-bn-border">
            {group.fields.map((field) => (
              <div
                key={field.key}
                className="grid gap-2 py-3 sm:grid-cols-[minmax(160px,220px)_1fr] sm:items-center sm:gap-4"
              >
                <dt>
                  <label htmlFor={field.key} className="text-sm font-medium text-bn-text">
                    {field.label}
                  </label>
                  {field.hint && <p className="mt-0.5 text-xs text-bn-muted">{field.hint}</p>}
                </dt>
                <dd>
                  <FieldInput field={field} value={draft[field.key]} onChange={(v) => setField(field.key, v)} />
                </dd>
              </div>
            ))}
          </dl>
        </div>
      ))}

      <div className="fixed inset-x-0 bottom-0 z-40 border-t border-bn-border bg-bn-bg/95 px-3 py-3 backdrop-blur md:hidden pb-[max(0.75rem,env(safe-area-inset-bottom))]">
        <div className="mx-auto flex max-w-7xl gap-2">
          <button
            type="button"
            onClick={reset}
            disabled={dirtyKeys.length === 0 || saving}
            className="min-h-11 flex-1 rounded border border-bn-border px-3 text-sm text-bn-muted disabled:opacity-40"
          >
            撤销
          </button>
          <button
            type="button"
            onClick={save}
            disabled={dirtyKeys.length === 0 || saving}
            className="min-h-11 flex-[2] rounded bg-bn-yellow px-4 text-sm font-medium text-black disabled:opacity-40"
          >
            {saving ? "保存中…" : `保存 (${dirtyKeys.length})`}
          </button>
        </div>
      </div>
    </div>
  );
}

function FieldInput({
  field,
  value,
  onChange,
}: {
  field: ConfigField;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  if (field.type === "boolean") {
    return (
      <label className="inline-flex min-h-11 cursor-pointer items-center gap-3 sm:min-h-0 sm:gap-2">
        <input
          id={field.key}
          type="checkbox"
          checked={Boolean(value)}
          onChange={(e) => onChange(e.target.checked)}
          className="h-5 w-5 accent-bn-yellow sm:h-4 sm:w-4"
        />
        <span className="text-sm text-bn-muted">{Boolean(value) ? "开启" : "关闭"}</span>
      </label>
    );
  }

  if (field.type === "select" && field.options) {
    return (
      <select
        id={field.key}
        value={String(value ?? field.options[0]?.value ?? "")}
        onChange={(e) => onChange(e.target.value)}
        className="min-h-11 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 text-base sm:min-h-0 sm:max-w-xs sm:text-sm"
      >
        {field.options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
    );
  }

  return (
    <input
      id={field.key}
      type="number"
      inputMode="decimal"
      step={field.step ?? 1}
      min={field.min}
      max={field.max}
      value={value === undefined || value === null ? "" : String(value)}
      onChange={(e) => onChange(e.target.value === "" ? "" : Number(e.target.value))}
      className="min-h-11 w-full rounded border border-bn-border bg-bn-bg px-3 py-2 font-mono text-base sm:min-h-0 sm:max-w-xs sm:text-sm"
    />
  );
}
