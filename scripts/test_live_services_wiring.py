"""LiveMonitor 组合根应装配五类应用服务，门面仍转发到服务。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.config import load_config
from live.services.listing import ListingService
from live.services.notify import NotifyService
from live.services.open_flow import OpenFlowService
from live.services.patrol import PatrolService
from live.services.scan import ScanService
from live.state import MonitorState
from monitor import LiveMonitor


def main() -> None:
    cfg = load_config(ROOT / "config.yaml")
    mon = LiveMonitor(cfg)
    assert isinstance(mon.notify, NotifyService)
    assert isinstance(mon.open_flow, OpenFlowService)
    assert isinstance(mon.patrol, PatrolService)
    assert isinstance(mon.listings, ListingService)
    assert isinstance(mon.scan, ScanService)
    assert isinstance(mon.state, MonitorState)
    assert mon.config is mon.state.config

    # 状态显式共享：服务写 state，不摸 host 私有字段
    before = mon.state.stats["tickers"]
    mon.state.stats["tickers"] = before + 1
    assert mon.health()["tickers_processed"] == before + 1
    mon.state.stats["tickers"] = before

    # config property 与 state 同步
    mon.config = {**mon.config, "_monitor_state_probe": True}
    assert mon.state.config.get("_monitor_state_probe") is True

    # 门面仍可用（兼容旧调用方）
    assert mon._futures_venue_targets() == ["binance"]
    assert asyncio.run(mon.patrol.run_venue_spot_patrol()) is None

    # run() 任务应指向服务循环，而不是把逻辑堆回上帝对象
    src = Path(ROOT / "monitor.py").read_text()
    assert "self.patrol.position_patrol_loop(stop)" in src
    assert "self.scan.gainer_scan_loop(stop)" in src
    assert "self.listings.poll_upbit_listings()" in src
    assert "build_monitor_api_app" in src
    assert "from api.app import create_app" not in src
    assert "self.state.stats" in src or "MonitorState" in src

    # 服务源码不应再摸 host._stats 等隐式字段
    for name in ("scan.py", "open_flow.py", "patrol.py", "listing.py"):
        body = (ROOT / "live" / "services" / name).read_text()
        assert "self._h._stats" not in body
        assert "self._h._futures_pump_store" not in body
        assert "self._h.state." in body or name == "notify.py"

    print("test_live_services_wiring: OK")


if __name__ == "__main__":
    main()
