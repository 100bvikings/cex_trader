"""Basic Auth — 用户名密码优先来自环境变量 DASHBOARD_USERNAME / DASHBOARD_PASSWORD。"""

from __future__ import annotations

import base64
import secrets
from typing import Any

from fastapi import HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

security = HTTPBasic(auto_error=False)


def get_auth_config(config: dict[str, Any]) -> dict[str, str]:
    auth = config.get("dashboard", {}).get("auth", {})
    return {
        "username": auth.get("username", ""),
        "password": auth.get("password", ""),
        "enabled": bool(auth.get("enabled", True)),
    }


def verify_credentials(username: str, password: str, config: dict[str, Any]) -> bool:
    auth = get_auth_config(config)
    if not auth["enabled"]:
        return True
    if not auth["username"] or not auth["password"]:
        return False
    ok_user = secrets.compare_digest(username, auth["username"])
    ok_pass = secrets.compare_digest(password, auth["password"])
    return ok_user and ok_pass


def require_auth(request: Request, config: dict[str, Any]) -> None:
    auth = get_auth_config(config)
    if not auth["enabled"]:
        return

    creds: HTTPBasicCredentials | None = getattr(request.state, "basic_creds", None)
    if creds and verify_credentials(creds.username, creds.password, config):
        return

    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
            user, _, pwd = decoded.partition(":")
            if verify_credentials(user, pwd, config):
                return
        except Exception:
            pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
        headers={"WWW-Authenticate": "Basic"},
    )


def parse_ws_auth(auth_param: str | None, config: dict[str, Any]) -> bool:
    auth = get_auth_config(config)
    if not auth["enabled"]:
        return True
    if not auth_param:
        return False
    token = auth_param
    if token.startswith("Basic "):
        token = token[6:]
    try:
        decoded = base64.b64decode(token).decode("utf-8")
        user, _, pwd = decoded.partition(":")
        return verify_credentials(user, pwd, config)
    except Exception:
        return False
