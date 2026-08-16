"""持久化辅助。"""

from __future__ import annotations

import json
import signal
from pathlib import Path
from typing import Any, Callable


class GracefulShutdown:
    def __init__(self, on_shutdown: Callable[[], None] | None = None) -> None:
        self._callbacks: list[Callable[[], None]] = []
        if on_shutdown:
            self._callbacks.append(on_shutdown)
        self._setup()

    def register(self, cb: Callable[[], None]) -> None:
        self._callbacks.append(cb)

    def _setup(self) -> None:
        def handler(signum, frame):  # noqa: ARG001
            for cb in self._callbacks:
                try:
                    cb()
                except Exception:
                    pass

        signal.signal(signal.SIGTERM, handler)
        signal.signal(signal.SIGINT, handler)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str))
