"""配置文件读写与热加载。"""

from __future__ import annotations

import logging
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.aggressive import apply_aggressive_mode
from core.config import apply_env_overrides, get_nested, load_dotenv

logger = logging.getLogger(__name__)

# Dashboard 可在线修改的键：只限风控与运维开关。策略参数（开平仓、评分、仓位、止盈止损）
# 只能改 config.yaml 走 PR，由「回测门禁」把关。在线修改写入 data/config_overrides.yaml，
# 部署时 git reset 不会冲掉它，config.yaml 始终与仓库一致。
ONLINE_EDITABLE_KEYS: frozenset[str] = frozenset(
    {
        "trading.circuit_breaker.manual_pause",
        "trading.circuit_breaker.enabled",
        "trading.circuit_breaker.daily_loss_limit_usdt",
        "trading.circuit_breaker.max_consecutive_losses",
        "trading.circuit_breaker.pause_hours",
        "trading.exchange_baseline_usdt",
        "upbit.enabled",
        "upbit.telegram_alert",
        "upbit.x.enabled",
    }
)


class LockedConfigKeyError(ValueError):
    def __init__(self, keys: list[str]) -> None:
        super().__init__(", ".join(keys))
        self.keys = keys


def _flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    if not isinstance(data, dict):
        return {prefix: data} if prefix else {}
    out: dict[str, Any] = {}
    for k, v in data.items():
        out.update(_flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    return out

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

    def __init__(
        self,
        path: Path | str,
        *,
        aggressive_cli: bool = False,
        overrides_path: Path | str | None = None,
    ) -> None:
        self.path = Path(path)
        self.overrides_path = (
            Path(overrides_path) if overrides_path else self.path.parent / "data" / "config_overrides.yaml"
        )
        self.aggressive_cli = aggressive_cli
        self._lock = threading.Lock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._file_mtime: tuple[float, float] = (0.0, 0.0)
        self._last_reload_at: str | None = None
        self._touch_mtime()

    def _mtimes(self) -> tuple[float, float]:
        return tuple(  # type: ignore[return-value]
            p.stat().st_mtime if p.exists() else 0.0 for p in (self.path, self.overrides_path)
        )

    def _touch_mtime(self) -> None:
        self._file_mtime = self._mtimes()

    def add_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(cb)

    def get_overrides(self) -> dict[str, Any]:
        """在线修改的值（只取白名单内的键，文件里多出来的键忽略）。"""
        with self._lock:
            raw = _load_file_raw(self.overrides_path)
        flat = _flatten(raw)
        ignored = sorted(k for k in flat if k not in ONLINE_EDITABLE_KEYS)
        if ignored:
            logger.warning("Ignoring non-editable keys in %s: %s", self.overrides_path, ignored)
        return {k: v for k, v in flat.items() if k in ONLINE_EDITABLE_KEYS}

    def _merged(self) -> dict[str, Any]:
        with self._lock:
            cfg = deepcopy(_load_file_raw(self.path))
        for key, value in self.get_overrides().items():
            set_nested(cfg, key, value)
        return cfg

    def get_effective(self) -> dict[str, Any]:
        """config.yaml + 在线覆盖 + env 覆盖 + 妖币模式（若启用）。"""
        load_dotenv()
        cfg = self._merged()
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
        cfg = self._merged()
        return {key: get_nested(cfg, key) for key in schema_keys}

    def save_updates(self, updates: list[dict[str, Any]]) -> dict[str, Any]:
        """写入在线覆盖文件并触发热加载。updates: [{key, value}, ...]；只接受 ONLINE_EDITABLE_KEYS。"""
        locked = [str(item["key"]) for item in updates if str(item["key"]) not in ONLINE_EDITABLE_KEYS]
        if locked:
            raise LockedConfigKeyError(locked)
        with self._lock:
            data = _load_file_raw(self.overrides_path)
            for item in updates:
                set_nested(data, str(item["key"]), item["value"])
            _save_file_raw(self.overrides_path, data)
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
        """检测 config.yaml 或在线覆盖文件的变更（如另一进程写入），有变更则热加载。"""
        if not self.path.exists():
            return None
        mtimes = self._mtimes()
        if mtimes == self._file_mtime:
            return None
        self._file_mtime = mtimes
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
