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
from monitor import LiveMonitor


def main() -> None:
    mon = LiveMonitor(load_config(ROOT / "config.yaml"))
    assert isinstance(mon.notify, NotifyService)
    assert isinstance(mon.open_flow, OpenFlowService)
    assert isinstance(mon.patrol, PatrolService)
    assert isinstance(mon.listings, ListingService)
    assert isinstance(mon.scan, ScanService)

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

    print("test_live_services_wiring: OK")


if __name__ == "__main__":
    main()
