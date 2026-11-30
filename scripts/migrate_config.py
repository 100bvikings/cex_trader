"""一键迁移本地 config.yaml 到 2026-11-30 策略修正版。

用法（宿主机或容器内均可）：

    python scripts/migrate_config.py                 # 默认改 ./config.yaml
    python scripts/migrate_config.py path/to/config.yaml

    # Docker 部署（config.yaml 已挂载到 /app/config.yaml）：
    docker compose run --rm monitor sh -c "cd /app && python scripts/migrate_config.py"

做的事（幂等，重复执行不会重复修改）：

1. 删除已失效的买入豁免键：exclude_score_ranges /
   confirm_1h_exempt_min_score / rsi_exempt_min_score（所有出现处）。
2. K 线形态 three_white_soldiers 分值 → 10（原 50 为过拟合残留）。
3. 在 scoring.sell_risk 与 aggressive_mode.sell_risk 下补充
   stagnant_exit（enabled: true, min_hold_hours: 8, max_pnl_pct: 1.0）。

逐行文本编辑，保留你文件里的注释与键顺序；修改前自动备份为
config.yaml.bak-<时间戳>，改完用 YAML 解析校验，失败自动回滚。
"""

from __future__ import annotations

import re
import shutil
import sys
import time
from pathlib import Path

REMOVED_SCALAR_KEYS = ("confirm_1h_exempt_min_score", "rsi_exempt_min_score")
STAGNANT_BLOCK = ("stagnant_exit:", "  enabled: true", "  min_hold_hours: 8", "  max_pnl_pct: 1.0")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def remove_exempt_keys(lines: list[str]) -> tuple[list[str], list[str]]:
    """删除豁免标量键与 exclude_score_ranges 列表块。"""
    out: list[str] = []
    changes: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if any(stripped.startswith(f"{k}:") for k in REMOVED_SCALAR_KEYS):
            changes.append(f"删除 L{i + 1}: {stripped}")
            i += 1
            continue
        if stripped.startswith("exclude_score_ranges:"):
            base = _indent(line)
            changes.append(f"删除 L{i + 1}: {stripped}")
            i += 1
            # 吃掉列表项/子行：更深缩进的，或与键同缩进的 "- xxx" 列表项（YAML 两种写法都合法）
            while i < len(lines):
                nxt = lines[i]
                ns = nxt.strip()
                deeper = _indent(nxt) > base
                sibling_item = _indent(nxt) == base and ns.startswith("-")
                if ns and not deeper and not sibling_item:
                    break
                if ns:
                    changes.append(f"删除 L{i + 1}: {ns}")
                i += 1
            continue
        out.append(line)
        i += 1
    return out, changes


def fix_pattern_score(lines: list[str]) -> tuple[list[str], list[str]]:
    """scores 下的 three_white_soldiers: <数字> → 10（params 下的无行内值，不会误伤）。"""
    out: list[str] = []
    changes: list[str] = []
    pat = re.compile(r"^(\s*)three_white_soldiers:\s*([0-9.]+)\s*(#.*)?$")
    for idx, line in enumerate(lines):
        m = pat.match(line)
        if m and float(m.group(2)) != 10:
            out.append(f"{m.group(1)}three_white_soldiers: 10\n")
            changes.append(f"L{idx + 1}: three_white_soldiers {m.group(2)} → 10")
        else:
            out.append(line)
    return out, changes


def add_stagnant_exit(lines: list[str]) -> tuple[list[str], list[str]]:
    """在每个 sell_risk: 块内补 stagnant_exit（已存在则跳过）。"""
    out: list[str] = []
    changes: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        if line.strip() == "sell_risk:":
            base = _indent(line)
            # 扫描块范围，检查是否已有 stagnant_exit
            j = i + 1
            has_stagnant = False
            while j < len(lines):
                nxt = lines[j]
                if nxt.strip() and _indent(nxt) <= base:
                    break
                if nxt.strip().startswith("stagnant_exit:"):
                    has_stagnant = True
                j += 1
            if not has_stagnant:
                child_indent = " " * (base + 2)
                for part in STAGNANT_BLOCK:
                    out.append(f"{child_indent}{part}\n")
                changes.append(f"L{i + 1} sell_risk: 下新增 stagnant_exit(8h/+1%)")
        i += 1
    return out, changes


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "config.yaml")
    if not path.exists():
        print(f"找不到 {path}，请在项目根目录运行或传入路径。")
        return 1

    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)

    all_changes: list[str] = []
    lines, ch = remove_exempt_keys(lines)
    all_changes += ch
    lines, ch = fix_pattern_score(lines)
    all_changes += ch
    lines, ch = add_stagnant_exit(lines)
    all_changes += ch

    if not all_changes:
        print(f"{path} 已是最新配置，无需修改。")
        return 0

    backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, backup)
    path.write_text("".join(lines), encoding="utf-8")

    try:
        import yaml

        yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # 校验失败回滚
        shutil.copy2(backup, path)
        print(f"修改后 YAML 校验失败，已回滚：{exc}")
        return 1

    print(f"已修改 {path}（备份: {backup.name}）：")
    for c in all_changes:
        print(f"  - {c}")
    print("\n下一步：docker compose build monitor api && docker compose up -d")
    return 0


if __name__ == "__main__":
    sys.exit(main())
