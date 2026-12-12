"""Monitor 进程内嵌写 API 的装配入口。

把 FastAPI create_app 从 monitor 主模块 import 图中摘出，
组合根只在 run() 时调用本模块（依赖倒置 / ISP）。
"""

from __future__ import annotations

from typing import Any


def build_monitor_api_app(
    config: dict[str, Any],
    *,
    monitor: Any,
    config_manager: Any = None,
):
    from api.app import create_app, set_monitor

    set_monitor(monitor)
    return create_app(
        config,
        config_manager=config_manager,
        read_only=False,
        write_proxy_url=None,
    )
