"""配置文件读写与热加载。"""

from __future__ import annotations

import logging
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.aggressive import apply_aggressive_mode
from core.config import apply_env_overrides, get_nested, load_config

logger = logging.getLogger(__name__)

try:
    from ruamel.yaml import YAML

    _yaml = YAML()
    _yaml.preserve_quotes = True
    _yaml.width = 4096
    _USE_RUAMEL = True
except ImportError:
    import yaml as _pyyaml

    _USE_RUAMEL = False


def set_nested(cfg: dict[str, Any], dotted_key: str, value: Any) -> None:
    parts = dotted_key.split(".")
    node: Any = cfg
    for part in parts[:-1]:
        if part not in node or not isinstance(node[part], dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def _load_file_raw(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if _USE_RUAMEL:
        data = _yaml.load(text)
    else:
        data = _pyyaml.safe_load(text)
    return data if isinstance(data, dict) else {}


def _save_file_raw(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if _USE_RUAMEL:
        with path.open("w", encoding="utf-8") as f:
            _yaml.dump(data, f)
    else:
        import yaml as pyyaml

        with path.open("w", encoding="utf-8") as f:
            pyyaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


class ConfigManager:
    """管理 config.yaml 的读取、保存与变更通知。"""

    def __init__(self, path: Path | str, *, aggressive_cli: bool = False) -> None:
        self.path = Path(path)
        self.aggressive_cli = aggressive_cli
        self._lock = threading.Lock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._file_mtime: float = 0.0
        self._last_reload_at: str | None = None
        self._touch_mtime()

    def _touch_mtime(self) -> None:
        if self.path.exists():
            self._file_mtime = self.path.stat().st_mtime

    def add_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(cb)

    def get_effective(self) -> dict[str, Any]:
        """文件内容 + env 覆盖 + 妖币模式（若启用）。"""
        with self._lock:
            cfg = deepcopy(_load_file_raw(self.path))
        apply_env_overrides(cfg)
        if self.aggressive_cli or cfg.get("aggressive_mode", {}).get("enabled"):
            cfg = apply_aggressive_mode(
                {**cfg, "aggressive_mode": {**cfg.get("aggressive_mode", {}), "enabled": True}}
            )
        return cfg

    def get_file_values(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(_load_file_raw(self.path))

    def get_values_for_schema(self, schema_keys: list[str]) -> dict[str, Any]:
        file_cfg = self.get_file_values()
        return {key: get_nested(file_cfg, key) for key in schema_keys}

    def save_updates(self, updates: list[dict[str, Any]]) -> dict[str, Any]:
        """写入 config.yaml 并触发热加载。updates: [{key, value}, ...]"""
        with self._lock:
            data = _load_file_raw(self.path)
            for item in updates:
                key = str(item["key"])
                set_nested(data, key, item["value"])
            _save_file_raw(self.path, data)
            self._touch_mtime()
        effective = self.get_effective()
        self._last_reload_at = datetime.now(timezone.utc).isoformat()
        logger.info("Config saved (%d fields), hot reload triggered", len(updates))
        for cb in self._listeners:
            try:
                cb(effective)
            except Exception as exc:
                logger.warning("Config listener error: %s", exc)
        return effective

    def reload_if_changed(self) -> dict[str, Any] | None:
        """检测本地文件变更（非 API 写入），有变更则热加载。"""
        if not self.path.exists():
            return None
        mtime = self.path.stat().st_mtime
        if mtime <= self._file_mtime + 1e-6:
            return None
        self._file_mtime = mtime
        effective = self.get_effective()
        self._last_reload_at = datetime.now(timezone.utc).isoformat()
        logger.info("Config file changed on disk, hot reload triggered")
        for cb in self._listeners:
            try:
                cb(effective)
            except Exception as exc:
                logger.warning("Config listener error: %s", exc)
        return effective

    @property
    def last_reload_at(self) -> str | None:
        return self._last_reload_at
