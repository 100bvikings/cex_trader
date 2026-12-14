"""回测页：读取随代码提交的门禁回测记录（backtest/history/*.json）。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

HISTORY_DIR = Path(__file__).resolve().parent.parent / "backtest" / "history"
SPEC_PATH = Path(__file__).resolve().parent.parent / "backtest" / "spec.yaml"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _load_all() -> list[dict[str, Any]]:
    if not HISTORY_DIR.exists():
        return []
    out = []
    for path in HISTORY_DIR.glob("*.json"):
        try:
            with path.open(encoding="utf-8") as f:
                out.append(json.load(f))
        except (OSError, ValueError):
            continue
    out.sort(key=lambda r: (r.get("created_at") or "", r.get("id") or ""), reverse=True)
    return out


def _summary(rec: dict[str, Any]) -> dict[str, Any]:
    result = rec.get("result") or {}
    dataset = dict(rec.get("dataset") or {})
    diagnostics = result.get("diagnostics") or {}
    if not dataset.get("holdout_months") and diagnostics.get("holdout_months"):
        dataset["holdout_months"] = list(diagnostics["holdout_months"])
    return {
        "id": rec.get("id"),
        "title": rec.get("title"),
        "description": rec.get("description"),
        "created_at": rec.get("created_at"),
        "pr": rec.get("pr"),
        "branch": rec.get("branch"),
        "head_commit": rec.get("head_commit"),
        "dataset": dataset,
        "metrics": result.get("metrics"),
        "metrics_is": result.get("metrics_is"),
        "metrics_oos": result.get("metrics_oos"),
        "diagnostics": {
            k: diagnostics[k]
            for k in (
                "holdout_months",
                "move_candidates",
                "technical_evaluations",
                "alert_candidates",
                "alerts_emitted",
                "exhaustion_evaluations",
            )
            if k in diagnostics
        }
        or None,
        "baseline": rec.get("baseline"),
        "verdict": rec.get("verdict"),
        "trades_hash": result.get("trades_hash"),
    }


def current_backtest() -> dict[str, Any] | None:
    records = _load_all()
    return records[0] if records else None


def list_backtests() -> dict[str, Any]:
    records = _load_all()
    gate: dict[str, Any] = {}
    try:
        import yaml

        with SPEC_PATH.open(encoding="utf-8") as f:
            spec = yaml.safe_load(f) or {}
        gate = dict(spec.get("gate") or {})
    except (OSError, ValueError):
        pass
    return {
        "items": [_summary(r) for r in records],
        "current": _summary(records[0]) if records else None,
        "gate": gate,
    }


def get_backtest(record_id: str) -> dict[str, Any] | None:
    if not _ID_RE.match(record_id or ""):
        return None
    path = HISTORY_DIR / f"{record_id}.json"
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        return json.load(f)
