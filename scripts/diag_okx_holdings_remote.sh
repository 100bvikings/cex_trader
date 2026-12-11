#!/usr/bin/env bash
# Run on VPS deploy dir: probe monitor + api holdings display.
set -euo pipefail

docker cp /tmp/diag_okx_holdings_display.py binance-pump-monitor:/tmp/diag_okx_holdings_display.py
docker cp /tmp/diag_okx_holdings_display.py binance-pump-api:/tmp/diag_okx_holdings_display.py

echo "=== monitor container (trading) ==="
docker exec -w /app -e PYTHONPATH=/app binance-pump-monitor python /tmp/diag_okx_holdings_display.py
echo

echo "=== api container env key presence ==="
docker exec binance-pump-api python - <<'PY'
import os
for k in (
    "OKX_DEMO_API_KEY",
    "OKX_DEMO_API_SECRET",
    "OKX_DEMO_PASSPHRASE",
    "BITGET_DEMO_API_KEY",
    "BINANCE_DEMO_API_KEY",
):
    v = (os.environ.get(k) or "").strip()
    print(f"  {k}={'MISSING' if not v else f'set(len={len(v)})'}")
PY

echo "=== api container holdings pipeline ==="
docker exec -w /app -e PYTHONPATH=/app binance-pump-api python /tmp/diag_okx_holdings_display.py

echo "=== curl api portfolio/positions (localhost) ==="
docker exec binance-pump-api python - <<'PY'
import json
import urllib.request

CASH = {"USDT", "USDC", "USD", "BUSD", "FDUSD", "DAI", "TUSD", "USDT-M"}

def get(path: str):
    req = urllib.request.Request(
        "http://127.0.0.1:8000" + path,
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode())

for path in (
    "/api/portfolio?venue=okx",
    "/api/positions/open?venue=okx",
    "/api/venues/balances?venue=okx",
):
    try:
        data = get(path)
    except Exception as exc:
        print(path, "FAIL", exc)
        continue
    if path.startswith("/api/portfolio"):
        hs = data.get("holdings") or []
        non_cash = [
            h.get("symbol")
            for h in hs
            if str(h.get("symbol") or "").upper() not in CASH
            and not str(h.get("symbol") or "").upper().endswith("USDT")
            or (
                str(h.get("symbol") or "").upper().endswith("USDT")
                and str(h.get("symbol") or "").upper() not in CASH
            )
        ]
        # simpler: anything not pure cash asset name / USDT cash
        non_cash = []
        for h in hs:
            sym = str(h.get("symbol") or "").upper()
            if sym in CASH:
                continue
            non_cash.append(sym)
        print(
            path,
            "cash",
            data.get("cash_usdt"),
            "pos_val",
            data.get("positions_value_usdt"),
            "holdings_n",
            len(hs),
            "non_cash",
            non_cash[:10],
            "connected",
            data.get("connected"),
            "error",
            data.get("error"),
        )
    elif path.startswith("/api/positions"):
        items = data if isinstance(data, list) else (data.get("items") or data)
        if isinstance(items, list):
            print(
                path,
                "n",
                len(items),
                "syms",
                [p.get("symbol") for p in items[:8]],
            )
        else:
            print(path, "unexpected", type(data), data)
    else:
        items = data.get("items") or []
        row = items[0] if items else {}
        bals = row.get("balances") or []
        print(
            path,
            "connected",
            row.get("connected"),
            "equity",
            row.get("equity_usdt"),
            "bals",
            len(bals),
            "err",
            row.get("error"),
        )
PY
