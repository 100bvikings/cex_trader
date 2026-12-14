"""策略回测门禁。

    python -m backtest.gate run                      # 只跑回测并与基线对比，不写文件
    python -m backtest.gate record --title "收紧技术入场"  # 跑回测并写入 backtest/history/
    python -m backtest.gate check --base-ref origin/main  # CI：校验 PR 是否满足合并条件

规则：
- 回测成交明细（trades_hash）与基线一致 → 策略行为未变，直接通过，无需记录。
- 行为有变化 → PR 必须带一条与当前代码回测结果一致的记录，且净盈利 / 胜率满足 spec.yaml 的 gate。
- 数据集、模拟参数或引擎版本变化 → 「基线重建」，通过但在 Dashboard 上醒目标出，需人工审阅。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.dataset import load_dataset, load_spec, spec_hash  # noqa: E402

HISTORY_DIR = ROOT / "backtest" / "history"
HISTORY_REL = "backtest/history"
PASS_STATUSES = {"bootstrap", "unchanged", "improved", "rebaseline"}
STATUS_LABEL = {
    "bootstrap": "首个基线",
    "unchanged": "策略未变化",
    "improved": "提升，可合并",
    "rejected": "禁止合并",
    "rebaseline": "基线重建（需人工审阅）",
}


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def load_local_records() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not HISTORY_DIR.exists():
        return out
    for path in sorted(HISTORY_DIR.glob("*.json")):
        with path.open(encoding="utf-8") as f:
            out[path.name] = json.load(f)
    return out


def load_ref_records(ref: str) -> dict[str, dict[str, Any]]:
    try:
        names = _git("ls-tree", "--name-only", f"{ref}:{HISTORY_REL}").split()
    except subprocess.CalledProcessError:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name in names:
        if name.endswith(".json"):
            out[name] = json.loads(_git("show", f"{ref}:{HISTORY_REL}/{name}"))
    return out


def latest(records: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if not records:
        return None
    return max(records.values(), key=lambda r: (r.get("created_at") or "", r.get("id") or ""))


def compare(
    metrics: dict[str, Any], base: dict[str, Any], gate: dict[str, Any]
) -> tuple[bool, list[str], dict[str, Any]]:
    delta = {
        k: round(float(metrics.get(k) or 0) - float(base.get(k) or 0), 4)
        for k in ("trades", "win_rate", "net_pnl_usdt", "max_drawdown_pct", "profit_factor")
    }
    reasons: list[str] = []
    ok = True
    min_trades = int(gate.get("min_trades", 0))
    if int(metrics.get("trades") or 0) < min_trades:
        ok = False
        reasons.append(f"成交 {metrics.get('trades')} 笔 < 最低 {min_trades} 笔，样本不足")
    new_pnl, old_pnl = float(metrics["net_pnl_usdt"]), float(base["net_pnl_usdt"])
    if gate.get("require_net_pnl_increase", True):
        if new_pnl > old_pnl:
            reasons.append(f"样本内净盈利 {old_pnl:+.2f} → {new_pnl:+.2f} U，提升")
        else:
            ok = False
            reasons.append(f"样本内净盈利 {old_pnl:+.2f} → {new_pnl:+.2f} U，未提升")
    new_wr, old_wr = float(metrics["win_rate"]), float(base["win_rate"])
    if gate.get("require_win_rate_increase", False):
        if new_wr > old_wr:
            reasons.append(f"样本内胜率 {old_wr:.2f}% → {new_wr:.2f}%，提升")
        else:
            ok = False
            reasons.append(f"样本内胜率 {old_wr:.2f}% → {new_wr:.2f}%，未提升")
    else:
        if new_wr >= old_wr:
            reasons.append(f"样本内胜率 {old_wr:.2f}% → {new_wr:.2f}%，未下降")
        else:
            ok = False
            reasons.append(f"样本内胜率 {old_wr:.2f}% → {new_wr:.2f}%，下降")
    return ok, reasons, delta


def _scorecard(result: dict[str, Any]) -> dict[str, Any]:
    """策略对比优先用样本内；旧记录没有 metrics_is 时回退全样本。"""
    return result.get("metrics_is") or result["metrics"]


def check_oos(result: dict[str, Any], gate: dict[str, Any]) -> list[str]:
    """样本外防过拟合门槛；未配置 holdout 时跳过。"""
    oos_gate = gate.get("oos") or {}
    metrics_oos = result.get("metrics_oos")
    holdout = (result.get("diagnostics") or {}).get("holdout_months") or []
    if not holdout or not metrics_oos:
        return []
    problems: list[str] = []
    min_trades = int(oos_gate.get("min_trades", 0))
    trades = int(metrics_oos.get("trades") or 0)
    if trades < min_trades:
        problems.append(f"样本外成交 {trades} 笔 < 最低 {min_trades} 笔")
    min_pnl = oos_gate.get("min_net_pnl_usdt")
    if min_pnl is not None and float(metrics_oos.get("net_pnl_usdt") or 0) < float(min_pnl):
        problems.append(
            f"样本外净盈利 {float(metrics_oos['net_pnl_usdt']):+.2f} U < 地板 {float(min_pnl):+.2f} U"
        )
    min_wr = oos_gate.get("min_win_rate")
    if min_wr is not None and float(metrics_oos.get("win_rate") or 0) < float(min_wr):
        problems.append(
            f"样本外胜率 {float(metrics_oos['win_rate']):.2f}% < 下限 {float(min_wr):.2f}%"
        )
    return problems


def evaluate(
    result: dict[str, Any], baseline: dict[str, Any] | None, spec: dict[str, Any]
) -> dict[str, Any]:
    gate = spec.get("gate") or {}
    if baseline is None:
        problems = check_oos(result, gate)
        if problems:
            return {"status": "rejected", "reasons": ["尚无基线，但样本外未达标"] + problems, "delta": None}
        return {"status": "bootstrap", "reasons": ["尚无基线，本次结果作为首个基线"], "delta": None}
    base_res = baseline["result"]
    rebase: list[str] = []
    if baseline.get("spec_hash") != spec_hash(spec):
        rebase.append("回测数据集或模拟参数（spec.yaml）已修改")
    if int(base_res.get("engine_version") or 0) != int(result.get("engine_version") or 0):
        rebase.append(
            f"回测引擎版本 {base_res.get('engine_version')} → {result.get('engine_version')}"
        )
    if rebase:
        minimum = int(gate.get("min_trades", 0))
        count = result["metrics"]["trades"]
        if count < minimum:
            rebase.append(f"重建基线成交 {count} 笔 < 最低 {minimum} 笔，样本不足")
            return {"status": "rejected", "reasons": rebase, "delta": None}
        oos_problems = check_oos(result, gate)
        if oos_problems:
            return {"status": "rejected", "reasons": rebase + oos_problems, "delta": None}
        rebase.append("新旧基线口径不同，不判定策略表现提升或下降，请人工审阅")
        return {"status": "rebaseline", "reasons": rebase, "delta": None}
    if base_res.get("trades_hash") == result.get("trades_hash"):
        return {"status": "unchanged", "reasons": ["回测成交明细与基线完全一致"], "delta": None}
    ok, reasons, delta = compare(_scorecard(result), _scorecard(base_res), gate)
    oos_problems = check_oos(result, gate)
    if oos_problems:
        ok = False
        reasons = reasons + oos_problems
    return {"status": "improved" if ok else "rejected", "reasons": reasons, "delta": delta}


def run_backtest(spec: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    from backtest.replay import run_replay

    dataset = load_dataset(spec)
    return run_replay(dataset), dataset


def _slug(title: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-").lower()
    return s[:40] or "change"


def _git_info() -> dict[str, Any]:
    info: dict[str, Any] = {}
    try:
        info["branch"] = _git("rev-parse", "--abbrev-ref", "HEAD").strip()
        info["head_commit"] = _git("rev-parse", "HEAD").strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass
    return info


def build_record(
    *,
    title: str,
    description: str,
    pr: int | None,
    result: dict[str, Any],
    dataset: Any,
    spec: dict[str, Any],
    baseline: dict[str, Any] | None,
    verdict: dict[str, Any],
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    rid = f"{now.strftime('%Y%m%d-%H%M%S')}-{_slug(title)}"
    ds = spec["dataset"]
    return {
        "id": rid,
        "title": title,
        "description": description,
        "created_at": now.isoformat(timespec="seconds"),
        "pr": pr,
        **_git_info(),
        "spec_hash": spec_hash(spec),
        "dataset_id": dataset.dataset_id,
        "dataset": {
            "months": list(ds["months"]),
            "warmup_months": list(ds.get("warmup_months") or []),
            "holdout_months": list(ds.get("holdout_months") or []),
            "interval": ds["interval"],
            "symbols": len(ds["symbols"]),
        },
        "simulation": dict(spec.get("simulation") or {}),
        "gate": dict(spec.get("gate") or {}),
        "result": result,
        "baseline": (
            {
                "id": baseline["id"],
                "title": baseline.get("title"),
                "metrics": baseline["result"]["metrics"],
                "trades_hash": baseline["result"].get("trades_hash"),
            }
            if baseline
            else None
        ),
        "verdict": verdict,
    }


def format_summary(
    result: dict[str, Any],
    baseline: dict[str, Any] | None,
    verdict: dict[str, Any],
    *,
    extra: list[str] | None = None,
) -> str:
    m = result["metrics"]
    m_is = result.get("metrics_is") or m
    m_oos = result.get("metrics_oos")
    b = _scorecard(baseline["result"]) if baseline and verdict["status"] != "rebaseline" else None
    status = verdict["status"]
    icon = "✅" if status in PASS_STATUSES else "❌"
    lines = [f"## {icon} 回测门禁：{STATUS_LABEL.get(status, status)}", ""]
    for r in verdict.get("reasons") or []:
        lines.append(f"- {r}")
    for r in extra or []:
        lines.append(f"- {r}")
    lines += ["", "| 指标 | 基线(样本内) | 本次样本内 | 全样本 | 样本外 |", "|---|---:|---:|---:|---:|"]

    def cell(src: dict[str, Any] | None, key: str, fmt: str) -> str:
        if not src or src.get(key) is None:
            return "—"
        return fmt.format(src[key])

    def row(label: str, key: str, fmt: str) -> None:
        lines.append(
            f"| {label} | {cell(b, key, fmt)} | {cell(m_is, key, fmt)} "
            f"| {cell(m, key, fmt)} | {cell(m_oos, key, fmt)} |"
        )

    row("成交笔数", "trades", "{}")
    row("胜率", "win_rate", "{:.2f}%")
    row("净盈利 (U)", "net_pnl_usdt", "{:+.2f}")
    row("收益率", "return_pct", "{:+.2f}%")
    row("盈亏比 (PF)", "profit_factor", "{:.3f}")
    row("最大回撤", "max_drawdown_pct", "{:.2f}%")
    row("手续费+滑点 (U)", "fees_usdt", "{:.2f}")
    row("资金费 (U)", "funding_usdt", "{:+.2f}")
    diag = result.get("diagnostics")
    if diag:
        lines += [
            "",
            f"波动达标 {diag['move_candidates']} 次 → 技术评估 {diag['technical_evaluations']} 次"
            f" → 告警评分 {diag.get('alert_candidates', 0)} 次 / 发出 {diag.get('alerts_emitted', 0)} 次"
            f" → 合成泵峰 {diag.get('synthetic_pumps', 0)} 次"
            f" → 衰竭评估 {diag.get('exhaustion_evaluations', 0)} 次"
            f" → 成交 {m['trades']} 笔",
        ]
        if diag.get("holdout_months"):
            lines.append("样本外月份：" + "、".join(diag["holdout_months"]))
        if diag.get("missing_funding_archives"):
            lines.append("未计入缺失的资金费归档：" + "、".join(diag["missing_funding_archives"]))
    lines += [
        "",
        f"基线：`{baseline['id']}`" if baseline else "基线：无",
        f"成交指纹：`{result.get('trades_hash')}`",
    ]
    return "\n".join(lines) + "\n"


def _write_summary(path: str | None, text: str) -> None:
    print(text)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def cmd_run(args: argparse.Namespace) -> int:
    spec = load_spec()
    baseline = load_ref_records(args.base_ref) if args.base_ref else load_local_records()
    base = latest(baseline)
    result, _ = run_backtest(spec)
    verdict = evaluate(result, base, spec)
    print(format_summary(result, base, verdict))
    if args.json:
        Path(args.json).write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if verdict["status"] in PASS_STATUSES else 1


def cmd_record(args: argparse.Namespace) -> int:
    spec = load_spec()
    base_records = load_ref_records(args.base_ref) if args.base_ref else {}
    if not base_records:
        print(f"[gate] 读不到 {args.base_ref} 上的记录，改用本地最新记录作为基线")
        base_records = load_local_records()
    base = latest(base_records)
    result, dataset = run_backtest(spec)
    verdict = evaluate(result, base, spec)
    print(format_summary(result, base, verdict))
    if verdict["status"] == "unchanged" and not args.force:
        print("[gate] 策略行为未变化，无需新增记录。")
        return 0
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    for name in sorted(set(load_local_records()) - set(base_records)):
        (HISTORY_DIR / name).unlink()
        print(f"[gate] 移除本分支旧记录 {name}")
    record = build_record(
        title=args.title,
        description=args.description or "",
        pr=args.pr,
        result=result,
        dataset=dataset,
        spec=spec,
        baseline=base,
        verdict=verdict,
    )
    path = HISTORY_DIR / f"{record['id']}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"[gate] 已写入 {path.relative_to(ROOT)}，请与策略改动一起提交。")
    return 0 if verdict["status"] in PASS_STATUSES else 1


def cmd_check(args: argparse.Namespace) -> int:
    spec = load_spec()
    base_records = load_ref_records(args.base_ref)
    head_records = load_local_records()
    added = {k: v for k, v in head_records.items() if k not in base_records}
    base = latest(base_records)
    result, dataset = run_backtest(spec)
    verdict = evaluate(result, base, spec)
    status = verdict["status"]
    problems: list[str] = []
    if base and base["spec_hash"] == spec_hash(spec) and base["dataset_id"] != dataset.dataset_id:
        problems.append("同一考卷的行情或资金费归档指纹发生变化，请核对数据并显式重建基线")
    record = latest(added)
    if status == "unchanged":
        if added:
            problems.append(
                "策略行为与基线一致，无需回测记录；请删除 PR 新增的 "
                + "、".join(f"`{n}`" for n in sorted(added))
            )
        if problems:
            verdict = {**verdict, "status": "rejected"}
        _write_summary(args.summary, format_summary(result, base, verdict, extra=problems))
        return 1 if problems else 0

    hint = "请在合并最新 main 后运行 `python -m backtest.gate record --title \"改动说明\"` 并提交记录"
    if len(added) > 1:
        problems.append("PR 只能新增一条回测记录：" + "、".join(f"`{n}`" for n in sorted(added)))
    if record is None:
        problems.append(f"策略行为有变化，但 PR 没有新增回测记录。{hint}")
    else:
        if (
            record.get("dataset_id") != dataset.dataset_id
            or record.get("spec_hash") != spec_hash(spec)
            or record["result"].get("engine_version") != result["engine_version"]
            or record["result"].get("metrics") != result["metrics"]
        ):
            problems.append(f"记录 `{record['id']}` 的数据集、引擎版本或汇总指标与 CI 不一致。{hint}")
        if record["result"].get("trades_hash") != result.get("trades_hash"):
            problems.append(
                f"记录 `{record['id']}` 的成交指纹与 CI 回测结果不一致"
                f"（{record['result'].get('trades_hash')} ≠ {result.get('trades_hash')}）。{hint}"
            )
        rec_base = (record.get("baseline") or {}).get("id")
        if rec_base != (base or {}).get("id"):
            problems.append(
                f"记录对比的基线 `{rec_base}` 不是 main 上的最新基线 `{(base or {}).get('id')}`。{hint}"
            )
    passed = status in PASS_STATUSES and not problems
    if problems:
        verdict = {**verdict, "status": "rejected" if status != "rejected" else status}
    _write_summary(args.summary, format_summary(result, base, verdict, extra=problems))
    return 0 if passed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backtest.gate", description="策略回测门禁")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="跑回测并与基线对比（不写文件）")
    p_run.add_argument("--base-ref", default=None, help="用该 git ref 上的最新记录作基线")
    p_run.add_argument("--json", default=None, help="把完整结果写到该文件")
    p_run.set_defaults(func=cmd_run)

    p_rec = sub.add_parser("record", help="跑回测并写入 backtest/history/")
    p_rec.add_argument("--title", required=True, help="这次策略调整的一句话说明")
    p_rec.add_argument("--description", default="", help="补充说明")
    p_rec.add_argument("--pr", type=int, default=None, help="关联 PR 编号")
    p_rec.add_argument("--base-ref", default="origin/main", help="基线所在的 git ref")
    p_rec.add_argument("--force", action="store_true", help="策略未变化也写记录")
    p_rec.set_defaults(func=cmd_record)

    p_chk = sub.add_parser("check", help="CI 门禁")
    p_chk.add_argument("--base-ref", required=True)
    p_chk.add_argument("--summary", default=None, help="追加 Markdown 摘要（GITHUB_STEP_SUMMARY）")
    p_chk.set_defaults(func=cmd_check)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
