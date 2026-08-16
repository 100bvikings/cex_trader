"""配置加载。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


def _load_dotenv() -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def apply_env_overrides(cfg: dict[str, Any]) -> dict[str, Any]:
    """环境变量覆盖敏感配置（优先于 config.yaml）。"""
    tg = cfg.setdefault("telegram", {})
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token:
        tg["bot_token"] = token
    if chat_id:
        tg["chat_id"] = chat_id
    if os.environ.get("TELEGRAM_ENABLED", "").lower() in ("1", "true", "yes"):
        tg["enabled"] = True
    return cfg


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    _load_dotenv()
    if path is None:
        path = Path(__file__).resolve().parent.parent / "config.yaml"
    with Path(path).open(encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return apply_env_overrides(cfg)


def get_nested(cfg: dict[str, Any], dotted_key: str, default: Any = None) -> Any:
    node: Any = cfg
    for part in dotted_key.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node
