#!/usr/bin/env python3
"""VPS 诊断：币安行情信号源为何 unknown。"""

from __future__ import annotations

import asyncio
import json
import subprocess
import urllib.request


def http_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def probe_ws(urls: list[str], timeout: float = 8.0) -> None:
    print("\n=== WS recv probe ===")
    try:
        import websockets
    except ImportError:
        print("websockets not installed in host python; skip")
        return

    async def one(url: str) -> str:
        try:
            async with websockets.connect(url, ping_interval=20, open_timeout=10) as ws:
                raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                data = json.loads(raw)
                if isinstance(data, list):
                    return f"OK list n={len(data)} s0={(data[0] or {}).get('s')}"
                if isinstance(data, dict) and "data" in data:
                    payload = data["data"]
                    n = len(payload) if isinstance(payload, list) else type(payload).__name__
                    return f"OK wrapped n={n}"
                return f"OK dict keys={list(data.keys())[:6]}"
        except Exception as exc:
            return f"FAIL {type(exc).__name__}: {exc}"

    async def all_urls() -> None:
        for u in urls:
            print(f"  {u}")
            print(f"    -> {await one(u)}")

    asyncio.run(all_urls())


def main() -> None:
    print("=== monitor :8080/health signal_sources ===")
    try:
        h = http_json("http://127.0.0.1:8080/health")
        print("started:", h.get("started"))
        print("tickers_processed:", h.get("tickers_processed"))
        for s in h.get("signal_sources") or []:
            print(
                f"  {s.get('id')}: status={s.get('status')} detail={s.get('detail')!r}"
            )
    except Exception as exc:
        print("health failed:", exc)

    print("\n=== api :8000/api/health signal_sources ===")
    try:
        h = http_json("http://127.0.0.1:8000/api/health")
        print("mode:", h.get("mode"))
        for s in h.get("signal_sources") or []:
            print(
                f"  {s.get('id')}: status={s.get('status')} detail={s.get('detail')!r}"
            )
    except Exception as exc:
        print("api health failed:", exc)

    print("\n=== docker compose ps ===")
    subprocess.run(["docker", "compose", "ps"], check=False)

    print("\n=== monitor logs (ws/ticker/error) ===")
    subprocess.run(
        [
            "docker",
            "compose",
            "logs",
            "monitor",
            "--tail",
            "80",
        ],
        check=False,
    )

    probe_ws(
        [
            "wss://fstream.binancefuture.com/ws/!ticker@arr",
            "wss://fstream.binance.com/ws/!ticker@arr",
        ]
    )


if __name__ == "__main__":
    main()
