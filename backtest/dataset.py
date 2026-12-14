"""门禁回测数据集：从 data.binance.vision 下载并校验分钟 K 线与资金费率。"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import yaml

from core.models import Candle

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "backtest" / "spec.yaml"
DEFAULT_CACHE_DIR = ROOT / "data" / "backtest_cache"


@dataclass
class SymbolData:
    symbol: str
    candles: list[Candle] | np.ndarray
    funding: list[tuple[int, float]] = field(default_factory=list)


@dataclass
class Dataset:
    spec: dict[str, Any]
    symbols: dict[str, SymbolData]
    checksums: dict[str, str]
    eval_start_ms: int
    eval_end_ms: int
    archives: dict[str, dict[str, Path]] = field(default_factory=dict)

    @property
    def dataset_id(self) -> str:
        h = hashlib.sha256()
        for name in sorted(self.checksums):
            h.update(f"{name}:{self.checksums[name]}\n".encode())
        return h.hexdigest()[:16]

    def windows(self) -> Iterator[tuple[int, int, dict[str, SymbolData]]]:
        """分段加载行情，跨段保留上月 K 线供多周期指标和滚动窗口使用。"""
        if not self.archives:
            yield self.eval_start_ms, self.eval_end_ms, self.symbols
            return
        ds = self.spec["dataset"]
        months = ds["months"]
        history: dict[str, np.ndarray] = {}
        for offset in range(0, len(months), 3):
            batch = months[offset : offset + 3]
            preload = ds.get("warmup_months", []) if offset == 0 else []
            start = _month_start_ms(batch[0])
            end = _month_start_ms(_next_month(batch[-1]))
            keep_from = _month_start_ms(batch[-1])
            window = {}
            for sym, paths in self.archives.items():
                parts = [history[sym]] if sym in history else []
                parts.extend(_parse_klines(paths[m]) for m in preload + batch if m in paths)
                if not parts:
                    continue  # 尚未上市
                rows = np.concatenate(parts)
                if (np.diff(rows[:, 0]) <= 0).any() or (rows[:, 0] % 60_000 != 0).any():
                    raise ValueError(f"{sym} 分钟线时间重复、乱序或未对齐")
                if (rows[:, 6] != rows[:, 0] + 59_999).any():
                    raise ValueError(f"{sym} 含非 1m 的 K 线")
                history[sym] = rows[rows[:, 0].searchsorted(keep_from):].copy()
                window[sym] = SymbolData(sym, rows, self.symbols[sym].funding)
            yield start, end, window


def load_spec(path: Path | str | None = None) -> dict[str, Any]:
    with open(path or SPEC_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def spec_hash(spec: dict[str, Any]) -> str:
    canon = yaml.safe_dump(
        {k: spec.get(k) for k in ("dataset", "simulation")}, sort_keys=True, allow_unicode=True
    )
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def _month_start_ms(month: str) -> int:
    from datetime import datetime, timezone

    y, m = (int(x) for x in month.split("-"))
    return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp() * 1000)


def _next_month(month: str) -> str:
    y, m = (int(x) for x in month.split("-"))
    return f"{y + (m == 12)}-{(m % 12) + 1:02d}"


def _fetch(url: str, *, attempts: int = 4) -> bytes:
    delay = 2.0
    for i in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise
            if i == attempts - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if i == attempts - 1:
                raise
        time.sleep(delay)
        delay *= 2
    raise RuntimeError("unreachable")


def _download_verified(url: str, dest: Path) -> str:
    """下载 zip 并按官方 .CHECKSUM 校验；返回 sha256。已缓存且校验通过则跳过下载。"""
    expected = _fetch(url + ".CHECKSUM").decode().split()[0].strip()
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == expected:
        return expected
    body = _fetch(url)
    actual = hashlib.sha256(body).hexdigest()
    if actual != expected:
        raise RuntimeError(f"checksum mismatch for {url}: {actual} != {expected}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    return expected


def _cached_or_download(url: str, dest: Path) -> str:
    sums = dest.with_suffix(dest.suffix + ".sha256")
    if dest.exists() and sums.exists():
        expected = sums.read_text().strip()
        if hashlib.sha256(dest.read_bytes()).hexdigest() == expected:
            return expected
    digest = _download_verified(url, dest)
    sums.write_text(digest)
    return digest


def _read_zip_rows(path: Path) -> list[list[str]]:
    with zipfile.ZipFile(path) as zf:
        name = zf.namelist()[0]
        text = zf.read(name).decode()
    rows = list(csv.reader(io.StringIO(text)))
    if rows and rows[0] and not rows[0][0].strip().lstrip("-").isdigit():
        rows = rows[1:]
    return [r for r in rows if r]


def _parse_klines(path: Path) -> np.ndarray:
    # 全年约 3900 万行。保留交易所前 11 列，避免为每根分钟线同时创建 Candle 和 list。
    with zipfile.ZipFile(path) as zf:
        raw = zf.read(zf.namelist()[0])
    rows = np.loadtxt(io.BytesIO(raw), delimiter=",", usecols=range(11), ndmin=2,
                      skiprows=int(raw.startswith(b"open_time,")))
    if not len(rows) or not np.isfinite(rows).all() or (rows[:, 1:5] <= 0).any():
        raise ValueError(f"无效行情：{path.name}")
    return rows


def _parse_funding(path: Path) -> list[tuple[int, float]]:
    return [(int(r[0]), float(r[2])) for r in _read_zip_rows(path)]


def load_dataset(
    spec: dict[str, Any] | None = None,
    *,
    cache_dir: Path | str | None = None,
    symbols: list[str] | None = None,
) -> Dataset:
    spec = spec or load_spec()
    ds = spec["dataset"]
    base = str(ds.get("source", "https://data.binance.vision")).rstrip("/")
    interval = ds["interval"]
    if interval != "1m":
        raise ValueError("回测引擎 v2 要求 1m 原始 K 线")
    warmup = list(ds.get("warmup_months") or [])
    months = list(ds["months"])
    all_months = warmup + months
    if not months or any(_next_month(a) != b for a, b in zip(all_months, all_months[1:])):
        raise ValueError("预热及考核月份必须升序且连续")
    holdout = list(ds.get("holdout_months") or [])
    if holdout and (any(m not in months for m in holdout) or holdout != sorted(holdout)):
        raise ValueError("holdout_months 必须是考核月份的有序子集")
    if holdout and set(holdout) == set(months):
        raise ValueError("holdout_months 不能覆盖全部考核月")
    syms = list(symbols or ds["symbols"])
    cache = Path(cache_dir or DEFAULT_CACHE_DIR)
    want_funding = bool((spec.get("simulation") or {}).get("funding", True))

    jobs: list[tuple[str, str, str, Path]] = []
    for sym in syms:
        first_month = ds.get("first_archive_month", {}).get(sym, all_months[0])
        for month in all_months:
            if month < first_month:
                continue
            name = f"{sym}-{interval}-{month}.zip"
            url = f"{base}/data/futures/um/monthly/klines/{sym}/{interval}/{name}"
            jobs.append(("kline", sym, url, cache / "klines" / sym / name))
            if want_funding and month in months:
                fname = f"{sym}-fundingRate-{month}.zip"
                furl = f"{base}/data/futures/um/monthly/fundingRate/{sym}/{fname}"
                jobs.append(("funding", sym, furl, cache / "funding" / sym / fname))

    def _run(job: tuple[str, str, str, Path]) -> tuple[str, str, Path, str]:
        kind, sym, url, dest = job
        try:
            return kind, sym, dest, _cached_or_download(url, dest)
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and kind == "funding":
                return kind, sym, dest, "missing"
            if exc.code == 404:
                raise RuntimeError(f"归档缺失：{url}（请从 spec.yaml 移除该币种或月份）") from exc
            raise

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_run, jobs))

    checksums: dict[str, str] = {}
    archives: dict[str, dict[str, Path]] = {s: {} for s in syms}
    funding: dict[str, list[tuple[int, float]]] = {s: [] for s in syms}
    for kind, sym, dest, digest in sorted(results, key=lambda r: str(r[2])):
        checksums[dest.name] = digest
        if digest == "missing":
            continue
        if kind == "kline":
            archives[sym][dest.stem[-7:]] = dest
        else:
            funding[sym].extend(_parse_funding(dest))

    return Dataset(
        spec=spec,
        symbols={sym: SymbolData(sym, [], sorted(funding[sym])) for sym in syms},
        archives=archives,
        checksums=checksums,
        eval_start_ms=_month_start_ms(months[0]),
        eval_end_ms=_month_start_ms(_next_month(months[-1])),
    )
