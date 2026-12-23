"""显式共享运行时状态（MonitorState）。

此前 config / pump_store / stats 等散挂在 LiveMonitor 私有字段上，
服务经 host._xxx 隐式共享。收成本对象后：
- 服务只读/写 state，不再依赖宿主私有命名
- 单测可直接构造 MonitorState
- 持久化只序列化本对象中约定字段
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _default_stats() -> dict[str, Any]:
    return {
        "tickers": 0,
        "alerts": 0,
        "started": datetime.now(timezone.utc).isoformat(),
    }


@dataclass
class MonitorState:
    """Live 编排层共享可变状态。"""

    config: dict[str, Any]
    stats: dict[str, Any] = field(default_factory=_default_stats)
    health_balance: float = 0.0
    health_wallets: dict[str, float] = field(
        default_factory=lambda: {"spot": 0.0, "usdt_m": 0.0}
    )
    volume_cache: dict[str, float] = field(default_factory=dict)
    gainer_scan_ts: dict[str, datetime] = field(default_factory=dict)
    symbol_pump_alerts: dict[str, dict] = field(default_factory=dict)
    futures_pump_store: dict[str, dict] = field(default_factory=dict)
    # 高分泵告警因追高跳过 → 等短周期回撤后再开多
    futures_long_pullback_store: dict[str, dict] = field(default_factory=dict)
    futures_tech_last: dict[str, datetime] = field(default_factory=dict)
    sector_heat: dict[str, float] = field(default_factory=dict)
    hot_symbols: set[str] = field(default_factory=set)
    funding_last_slot: str | None = None

    def replace_config(self, config: dict[str, Any]) -> None:
        """热加载：替换配置引用（dict 本身可变，这里换根对象）。"""
        self.config = config

    def apply_persisted_stats(self, stats: dict[str, Any] | None) -> None:
        if not stats:
            return
        for key in ("tickers", "alerts"):
            if key in stats:
                self.stats[key] = stats[key]

    def pump_store_for_persist(self) -> dict[str, dict]:
        """落库前把 datetime 转成 ISO 字符串。"""
        serializable: dict[str, dict] = {}
        for sym, meta in self.futures_pump_store.items():
            row = dict(meta)
            t = row.get("time")
            if isinstance(t, datetime):
                row["time"] = t.isoformat()
            serializable[sym] = row
        return serializable
