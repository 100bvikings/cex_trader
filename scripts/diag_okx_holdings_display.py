#!/usr/bin/env python3
"""Diagnose why OKX balances don't show in portfolio/positions UI."""

from __future__ import annotations

import json
import sys
from pathlib import Path

for p in (Path("/app"), Path(__file__).resolve().parents[1], Path.cwd()):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import yaml  # noqa: E402


def main() -> int:
    cfg_path = Path("/app/config.yaml")
    if not cfg_path.exists():
        cfg_path = Path("config.yaml")
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    from api.venue_portfolio import (
        build_venue_holdings,
        build_venue_open_positions,
        enrich_balance_rows,
        is_cash_asset,
    )
    from exchanges.registry import fetch_venue_accounts

    rows = fetch_venue_accounts(cfg, venue="okx")
    row = rows[0] if rows else {}
    bals = row.get("balances") or []
    print("=== okx account summary ===")
    print(
        json.dumps(
            {
                "connected": row.get("connected"),
                "error": row.get("error"),
                "equity_usdt": row.get("equity_usdt"),
                "spot_usdt": row.get("spot_usdt"),
                "balances_n": len(bals),
            },
            ensure_ascii=False,
        )
    )

    print("=== raw non-cash balances (with value_usdt) ===")
    non_cash = []
    for b in bals:
        asset = str(b.get("asset") or "").upper()
        if is_cash_asset(asset):
            continue
        non_cash.append(
            {
                "asset": asset,
                "total": b.get("total"),
                "value_usdt": b.get("value_usdt"),
                "avg_entry_price": b.get("avg_entry_price"),
            }
        )
    print(f"  n={len(non_cash)}")
    for x in non_cash[:25]:
        print(" ", x)

    print("=== enrich_balance_rows (first 12 non-cash) ===")
    enriched = enrich_balance_rows(cfg, venue="okx", balances=bals)
    en_nc = [e for e in enriched if not is_cash_asset(e["asset"])]
    print(f"  enriched_non_cash={len(en_nc)}")
    for e in en_nc[:12]:
        print(
            " ",
            {
                "asset": e["asset"],
                "qty": e["quantity"],
                "price": e["price"],
                "value_usdt": e["value_usdt"],
            },
        )
    zero_v = [e for e in en_nc if float(e.get("value_usdt") or 0) <= 0]
    print(f"  non_cash_value_le_0={len(zero_v)} assets={[z['asset'] for z in zero_v[:15]]}")

    holdings = build_venue_holdings(cfg, venue="okx", account_row=row)
    print("=== build_venue_holdings ===")
    print(
        json.dumps(
            {
                "cash_usdt": holdings.get("cash_usdt"),
                "positions_value_usdt": holdings.get("positions_value_usdt"),
                "total_usdt": holdings.get("total_usdt"),
                "holdings_n": len(holdings.get("holdings") or []),
                "non_cash_holdings": [
                    h
                    for h in (holdings.get("holdings") or [])
                    if not is_cash_asset(str(h.get("symbol") or ""))
                ][:15],
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    positions = build_venue_open_positions(cfg, venue="okx", account_row=row)
    print("=== build_venue_open_positions ===")
    print(f"  n={len(positions)}")
    for p in positions[:15]:
        print(
            " ",
            {
                "symbol": p.get("symbol"),
                "qty": p.get("quantity"),
                "mark": p.get("mark_price") or p.get("price"),
                "value": p.get("value_usdt"),
            },
        )

    print("=== ROOT_CAUSE_HINTS ===")
    missing_eq = [x for x in non_cash if not x.get("value_usdt")]
    if missing_eq:
        print(
            f"  {len(missing_eq)}/{len(non_cash)} non-cash balances missing eqUsd/value_usdt "
            f"→ enrich depends on ticker; 429/no market ⇒ value=0 ⇒ filtered from UI"
        )
        print("  missing:", [x["asset"] for x in missing_eq[:20]])
    if holdings.get("positions_value_usdt", 0) == 0 and non_cash:
        print(
            "  positions_value_usdt=0 while non-cash balances exist → "
            "display filter in build_venue_holdings (value<=0 skip)"
        )
    if len(positions) == 0 and non_cash:
        print(
            "  open_positions=[] while balances exist → "
            "qty/price/value < min_notional ($1) after enrich"
        )
    print("=== done ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# appended by agent — also verify via api process path if imported under /app
