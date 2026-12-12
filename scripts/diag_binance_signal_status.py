#!/usr/bin/env python3
"""VPS 诊断：币安行情信号源为何 unknown。"""

from __future__ import annotations

import json
import subprocess
import urllib.request


def http_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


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
            "120",
        ],
        check=False,
    )


if __name__ == "__main__":
    main()
