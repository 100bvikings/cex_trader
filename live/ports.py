"""服务间通信契约（进程内端口，非 RPC）。

LiveMonitor 是组合根：构造并注入各 Application Service。
服务之间不互相 new，只通过 host 上的端口调用：

  Scan ──intent──▶ OpenFlow ──副作用──▶ Notify
  Listing ──intent──▶ OpenFlow ──副作用──▶ Notify
  Patrol ──平仓──▶ Executor + Notify

共享可变状态（config / pump_store / stats）仍挂在 host 上，
下一阶段可再收成显式 MonitorState。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MonitorHost(Protocol):
    """组合根对外暴露的最小宿主面（服务只依赖本协议，不依赖整个 LiveMonitor）。"""

    config: dict[str, Any]
    config_path: Any
    config_manager: Any
    db: Any
    rest: Any
    paper: Any
    futures_paper: Any
    alert_manager: Any
    sell_detector: Any
    scoring: Any
    windows: Any
    resonance: Any
    listing: Any  # ListingDetector（领域检测器，非 ListingService）
    upbit: Any
    upbit_x: Any
    registry: Any
    exchange_traders: Any
    exchange_markets: Any
    exchange_router: Any
    signal_sources: Any
    binance_market_source: Any
    upbit_listing_source: Any
    live_spot: Any
    live_futures: Any
    wallets: Any

    # application services（由组合根注入）
    notify: Any
    open_flow: Any
    patrol: Any
    listings: Any
    scan: Any

    # 可变运行时状态
    _stats: dict[str, Any]
    _volume_cache: dict[str, float]
    _futures_pump_store: dict[str, Any]
    _futures_tech_last: dict[str, Any]
    _hot_symbols: set[str]
    _gainer_scan_ts: dict[str, Any]
    _sector_heat: dict[str, float]
    _funding_last_slot: str | None
    _symbol_pump_alerts: dict[str, Any]

    def _passes_liquidity(self, symbol: str, quote_volume_24h: float | None = None) -> bool: ...

    def _liquidity_skip_reason(
        self, symbol: str, quote_volume_24h: float | None = None
    ) -> str | None: ...

    def _prior_alert_context(
        self, symbol: str, signal_time: Any
    ) -> tuple[float | None, float | None]: ...

    def _record_pump_alert(self, symbol: str, signal_time: Any, metrics: Any) -> None: ...

    def _sync_upbit_source_flags(self, config: dict | None = None) -> None: ...

    def exchange_wallets(self) -> dict[str, float]: ...
