"""Live 编排层：Application Services + 组合根端口。

通信方式（同进程）：
- 组合根注入（Constructor Injection）
- 服务经 MonitorHost 端口互调
- 共享可变状态在 MonitorState（host.state）
- 看板副作用走 runtime.event_bus（已有 pub/sub）
- 不做服务间消息队列 / HTTP
"""

from live.services.listing import ListingService
from live.services.notify import NotifyService
from live.services.open_flow import OpenFlowService
from live.services.patrol import PatrolService
from live.services.scan import ScanService
from live.state import MonitorState

__all__ = [
    "ListingService",
    "MonitorState",
    "NotifyService",
    "OpenFlowService",
    "PatrolService",
    "ScanService",
]
