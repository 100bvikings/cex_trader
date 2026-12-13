"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import Link from "next/link";
import { StrategyConfigEditor } from "@/components/StrategyConfigEditor";
import { PatternCatalogPanel } from "@/components/PatternCatalogPanel";
import { QuantStrategyCatalogPanel } from "@/components/QuantStrategyCatalogPanel";
import { useVenueTitle } from "@/context/VenueContext";

type DocItem = { label: string; value: string };
type DocSection = {
  title: string;
  formula?: string;
  body?: string;
  items?: DocItem[];
};
type DocTab = { id: string; title: string; sections: DocSection[] };
type StrategyDocs = {
  aggressive_mode: boolean;
  tabs: DocTab[];
  dimension_labels: Record<string, string>;
};

const STATIC_TABS = [
  { id: "config", title: "策略配置" },
  { id: "patterns", title: "K线形态" },
  { id: "quant", title: "量化策略" },
];

export default function StrategyPage() {
  const venueTitle = useVenueTitle();
  const [docs, setDocs] = useState<StrategyDocs | null>(null);
  const [tab, setTab] = useState("config");

  useEffect(() => {
    apiFetch<StrategyDocs>("/api/strategy/docs").then(setDocs);
  }, []);

  const docTabs = docs?.tabs ?? [];
  const allTabs = [...STATIC_TABS, ...docTabs];
  const activeDoc = docTabs.find((t) => t.id === tab);
  const isStaticPanel = tab === "config" || tab === "patterns" || tab === "quant";

  return (
    <div className="space-y-4 sm:space-y-6">
      <div>
        <h1 className="text-xl font-semibold sm:text-2xl">策略说明</h1>
        <p className="mt-1 text-sm text-bn-muted">
          策略跨所共享（与顶部交易所切换无关）· 查看逻辑或热加载参数
          {venueTitle ? ` · 当前浏览：${venueTitle}` : ""}
          {docs?.aggressive_mode && (
            <span className="ml-2 text-bn-yellow">· 妖币激进模式已生效</span>
          )}
        </p>
      </div>

      <div className="mobile-nav-scroll flex gap-2 overflow-x-auto border-b border-bn-border pb-1">
        {allTabs.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={`shrink-0 rounded-t px-3 py-2 text-sm transition sm:px-4 ${
              tab === t.id
                ? "bg-bn-panel text-bn-yellow"
                : "text-bn-muted hover:text-bn-text"
            }`}
          >
            {t.title}
          </button>
        ))}
      </div>

      {tab === "config" && <StrategyConfigEditor />}
      {tab === "patterns" && <PatternCatalogPanel />}
      {tab === "quant" && <QuantStrategyCatalogPanel />}

      {!isStaticPanel && !activeDoc && (
        <div className="card py-16 text-center text-bn-muted">加载中…</div>
      )}

      {activeDoc && (
        <div className="space-y-4">
          {activeDoc.sections.map((sec) => (
            <SectionCard key={sec.title} section={sec} />
          ))}
        </div>
      )}

      {!isStaticPanel && (
        <div className="card border-dashed p-4 text-sm text-bn-muted">
          告警卡片上的六维分数可在
          <Link href="/alerts" className="mx-1 text-bn-yellow hover:underline">
            实时告警
          </Link>
          页展开查看；修改参数请使用「策略配置」标签页。
        </div>
      )}
    </div>
  );
}

function SectionCard({ section }: { section: DocSection }) {
  return (
    <div className="card p-5">
      <h2 className="font-medium">{section.title}</h2>
      {section.formula && (
        <pre className="mt-3 overflow-x-auto rounded border border-bn-border bg-bn-bg px-4 py-3 font-mono text-sm text-bn-yellow">
          {section.formula}
        </pre>
      )}
      {section.body && <p className="mt-3 text-sm leading-relaxed text-bn-muted">{section.body}</p>}
      {section.items && section.items.length > 0 && (
        <dl className="mt-4 divide-y divide-bn-border">
          {section.items.map((item) => (
            <div key={item.label} className="grid gap-1 py-3 sm:grid-cols-[140px_1fr] sm:gap-4">
              <dt className="text-sm font-medium text-bn-text">{item.label}</dt>
              <dd className="text-sm text-bn-muted">{item.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

export { type StrategyDocs };
