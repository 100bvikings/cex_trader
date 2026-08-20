#!/usr/bin/env python3
"""Dashboard API 独立进程入口（docker compose service: api）。"""

from api.__main__ import main

if __name__ == "__main__":
    main()
