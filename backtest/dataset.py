"""门禁回测数据集：从 data.binance.vision 下载并校验 5m K 线与资金费率。"""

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
from typing import Any

import yaml

from core.models import Candle

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "backtest" / "spec.yaml"
DEFAULT_CACHE_DIR = ROOT / "data" / "backtest_cache"


@dataclass
class SymbolData:
    symbol: str
    candles: list[Candle]
    funding: list[tuple[int, float]] = field(default_factory=list)


@dataclass
class Dataset:
    spec: dict[str, Any]
    symbols: dict[str, SymbolData]
    checksums: dict[str, str]
    eval_start_ms: int
    eval_end_ms: int

    @property
    def dataset_id(self) -> str:
        h = hashlib.sha256()
        for name in sorted(self.checksums):
            h.update(f"{name}:{self.checksums[name]}\n".encode())
        return h.hexdigest()[:16]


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


def _parse_klines(path: Path) -> list[Candle]:
    return [Candle.from_kline(r) for r in _read_zip_rows(path)]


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
    interval = str(ds.get("interval", "5m"))
    warmup = list(ds.get("warmup_months") or [])
    months = list(ds["months"])
    all_months = warmup + months
    syms = list(symbols or ds["symbols"])
    cache = Path(cache_dir or DEFAULT_CACHE_DIR)
    want_funding = bool((spec.get("simulation") or {}).get("funding", True))

    jobs: list[tuple[str, str, str, Path]] = []
    for sym in syms:
        for month in all_months:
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
    candles: dict[str, list[Candle]] = {s: [] for s in syms}
    funding: dict[str, list[tuple[int, float]]] = {s: [] for s in syms}
    for kind, sym, dest, digest in sorted(results, key=lambda r: str(r[2])):
        checksums[dest.name] = digest
        if digest == "missing":
            continue
        if kind == "kline":
            candles[sym].extend(_parse_klines(dest))
        else:
            funding[sym].extend(_parse_funding(dest))

    out: dict[str, SymbolData] = {}
    for sym in syms:
        seen: set[int] = set()
        cs = []
        for c in sorted(candles[sym], key=lambda c: c.open_time):
            if c.open_time in seen:
                continue
            seen.add(c.open_time)
            cs.append(c)
        out[sym] = SymbolData(sym, cs, sorted(funding[sym]))

    return Dataset(
        spec=spec,
        symbols=out,
        checksums=checksums,
        eval_start_ms=_month_start_ms(months[0]),
        eval_end_ms=_month_start_ms(_next_month(months[-1])),
    )
