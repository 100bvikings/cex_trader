"""API 服务入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.app import create_app
from core.config import load_config
from core.config_manager import ConfigManager


def main() -> None:
    parser = argparse.ArgumentParser(description="Dashboard API server")
    parser.add_argument("-c", "--config", default=str(ROOT / "config.yaml"))
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    config_manager = ConfigManager(args.config)
    config = config_manager.get_effective()
    read_only = config.get("runtime", {}).get("api_mode") == "external"
    write_proxy = str(config.get("runtime", {}).get("monitor_internal_url", "http://monitor:8081"))
    port = config.get("dashboard", {}).get("api_port", args.port)
    host = config.get("dashboard", {}).get("api_host", args.host)
    app = create_app(
        config,
        config_manager=config_manager,
        read_only=read_only,
        write_proxy_url=write_proxy if read_only else None,
    )
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
