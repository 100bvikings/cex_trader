#!/usr/bin/env python3
"""策略参数在线只读：只有风控/运维开关能在 Dashboard 修改，且写入 data/config_overrides.yaml。"""

from __future__ import annotations

import base64
import os
import sys
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.config_schema import STRATEGY_CONFIG_GROUPS  # noqa: E402
from core.circuit_breaker import evaluate_breaker  # noqa: E402
from core.config import load_config  # noqa: E402
from core.config_manager import ONLINE_EDITABLE_KEYS, ConfigManager, LockedConfigKeyError  # noqa: E402

STRATEGY_KEY = "trading.futures_paper.technical.min_confluence"
PAUSE_KEY = "trading.circuit_breaker.manual_pause"


def _workspace() -> tuple[tempfile.TemporaryDirectory, Path]:
    tmp = tempfile.TemporaryDirectory()
    cfg_path = Path(tmp.name) / "config.yaml"
    cfg_path.write_text((ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return tmp, cfg_path


def test_schema_marks_locked() -> None:
    fields = {f["key"]: f for g in STRATEGY_CONFIG_GROUPS for f in g["fields"]}
    assert set(ONLINE_EDITABLE_KEYS) <= set(fields), set(ONLINE_EDITABLE_KEYS) - set(fields)
    assert fields[PAUSE_KEY]["locked"] is False
    assert fields[STRATEGY_KEY]["locked"] is True
    assert fields["trading.profit_management.futures.stop_loss_pct"]["locked"] is True
    assert fields["aggressive_mode.enabled"]["locked"] is True
    # 可在线修改的分组排在前面
    first_locked = next(i for i, g in enumerate(STRATEGY_CONFIG_GROUPS) if all(f["locked"] for f in g["fields"]))
    assert all(all(f["locked"] for f in g["fields"]) for g in STRATEGY_CONFIG_GROUPS[first_locked:])


def test_save_goes_to_overrides() -> None:
    tmp, cfg_path = _workspace()
    with tmp:
        before = cfg_path.read_text(encoding="utf-8")
        mgr = ConfigManager(cfg_path)
        seen: list[dict] = []
        mgr.add_listener(seen.append)
        eff = mgr.save_updates([{"key": PAUSE_KEY, "value": True}])
        assert cfg_path.read_text(encoding="utf-8") == before, "config.yaml 不应被在线修改"
        assert mgr.overrides_path == cfg_path.parent / "data" / "config_overrides.yaml"
        assert yaml.safe_load(mgr.overrides_path.read_text())["trading"]["circuit_breaker"]["manual_pause"] is True
        assert eff["trading"]["circuit_breaker"]["manual_pause"] is True
        assert seen and seen[-1]["trading"]["circuit_breaker"]["manual_pause"] is True
        assert mgr.get_values_for_schema([PAUSE_KEY]) == {PAUSE_KEY: True}

        try:
            mgr.save_updates([{"key": STRATEGY_KEY, "value": 1}])
        except LockedConfigKeyError as exc:
            assert exc.keys == [STRATEGY_KEY]
        else:
            raise AssertionError("策略参数应拒绝在线修改")
        assert get(mgr.get_effective(), STRATEGY_KEY) != 1


def test_overrides_file_cannot_smuggle_strategy_keys() -> None:
    tmp, cfg_path = _workspace()
    with tmp:
        mgr = ConfigManager(cfg_path)
        original = get(mgr.get_effective(), STRATEGY_KEY)
        mgr.overrides_path.parent.mkdir(parents=True, exist_ok=True)
        mgr.overrides_path.write_text(
            yaml.safe_dump(
                {"trading": {"futures_paper": {"technical": {"min_confluence": 0.5}}, "exchange_baseline_usdt": 1234}}
            )
        )
        eff = mgr.get_effective()
        assert get(eff, STRATEGY_KEY) == original
        assert eff["trading"]["exchange_baseline_usdt"] == 1234


def test_reload_detects_overrides_change() -> None:
    tmp, cfg_path = _workspace()
    with tmp:
        writer = ConfigManager(cfg_path)
        reader = ConfigManager(cfg_path)
        assert reader.reload_if_changed() is None
        writer.save_updates([{"key": PAUSE_KEY, "value": True}])
        eff = reader.reload_if_changed()
        assert eff is not None and eff["trading"]["circuit_breaker"]["manual_pause"] is True
        assert reader.reload_if_changed() is None


def test_manual_pause_trips_breaker() -> None:
    from analysis.db import Database

    with tempfile.TemporaryDirectory() as d:
        db = Database(Path(d) / "t.db")
        cfg = {"trading": {"mode": "paper", "circuit_breaker": {"enabled": False, "manual_pause": True}}}
        with db.session() as conn:
            s = evaluate_breaker(conn, cfg, now=datetime(2026, 12, 14, tzinfo=timezone.utc))
            assert s.tripped and s.kind == "manual", s
            cfg["trading"]["circuit_breaker"]["manual_pause"] = False
            assert not evaluate_breaker(conn, cfg).tripped


def test_patch_endpoint() -> None:
    from fastapi.testclient import TestClient

    from api.app import create_app

    tmp, cfg_path = _workspace()
    with tmp:
        mgr = ConfigManager(cfg_path)
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        raw.setdefault("runtime", {})["db_path"] = str(cfg_path.parent / "data" / "trades.db")
        cfg_path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
        os.environ.update(DASHBOARD_AUTH_ENABLED="true", DASHBOARD_USERNAME="t", DASHBOARD_PASSWORD="p")
        cfg = deepcopy(load_config(cfg_path))
        creds = b"t:p"
        (cfg_path.parent / "data").mkdir(exist_ok=True)
        from analysis.db import Database

        Database(cfg["runtime"]["db_path"])
        client = TestClient(
            create_app(cfg, config_manager=mgr, read_only=False),
            headers={"Authorization": "Basic " + base64.b64encode(creds).decode()},
        )

        r = client.patch("/api/strategy/config", json={"updates": [{"key": STRATEGY_KEY, "value": 1}]})
        assert r.status_code == 403, r.text
        assert "回测门禁" in r.json()["detail"]

        r = client.patch("/api/strategy/config", json={"updates": [{"key": PAUSE_KEY, "value": True}]})
        assert r.status_code == 200, r.text
        assert r.json()["values"][PAUSE_KEY] is True

        r = client.get("/api/risk/circuit-breaker")
        assert r.status_code == 200 and r.json()["kind"] == "manual", r.text

        body = client.get("/api/strategy/config").json()
        assert body["overrides_path"].endswith("config_overrides.yaml")
        assert body["values"][PAUSE_KEY] is True


def get(cfg: dict, dotted: str):
    node = cfg
    for part in dotted.split("."):
        node = node[part]
    return node


if __name__ == "__main__":
    test_schema_marks_locked()
    test_save_goes_to_overrides()
    test_overrides_file_cannot_smuggle_strategy_keys()
    test_reload_detects_overrides_change()
    test_manual_pause_trips_breaker()
    test_patch_endpoint()
    print("ok")
