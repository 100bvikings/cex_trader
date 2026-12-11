#!/usr/bin/env python3
"""Liquidate all Binance spot holdings and purge local spot rows (futures-only cutover)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

for p in (Path("/app"), Path(__file__).resolve().parents[1], Path.cwd()):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

STABLES = {"USDT", "USDC", "BUSD", "FDUSD", "TUSD", "DAI"}


def _non_stable_balances(client) -> list[dict]:
    bals = client.request("GET", "/api/v3/account", signed=True)
    out = []
    for b in bals.get("balances") or []:
        asset = str(b.get("asset") or "").upper()
        free = float(b.get("free") or 0)
        locked = float(b.get("locked") or 0)
        if not asset or asset in STABLES:
            continue
        if free + locked > 0:
            out.append({"asset": asset, "free": free, "locked": locked})
    return out


def _try_dust_convert(client, assets: list[str]) -> dict:
    """Convert unsellable dust to BNB via Binance Convert Dust API."""
    if not assets:
        return {"skipped": True, "reason": "no assets"}
    # Demo trading often lacks /sapi; still attempt and report.
    try:
        return client.request(
            "POST",
            "/sapi/v1/asset/dust",
            {"asset": assets},
            signed=True,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc), "assets_n": len(assets)}


def main() -> int:
    import yaml
    from analysis.db import Database
    from trading.live_spot import LiveSpotExecutor

    cfg_path = Path("/app/config.yaml")
    if not cfg_path.exists():
        cfg_path = Path("config.yaml")
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    db_path = Path((cfg.get("runtime") or {}).get("db_path") or "/app/data/trades.db")
    if not db_path.exists():
        db_path = Path("/app/data/trades.db")
    db = Database(str(db_path))

    print("=== liquidate Binance spot free balances ===")
    # Temporarily force spot executor on for liquidate even if config disables spot
    live_cfg = dict(cfg)
    trading = dict(live_cfg.get("trading") or {})
    live = dict(trading.get("live") or {})
    live["spot_enabled"] = True
    trading["live"] = live
    trading["enabled"] = True
    live_cfg["trading"] = trading

    spot = LiveSpotExecutor(live_cfg, db, run_id="live")
    print("spot.enabled", spot.enabled, "mode", spot.mode)
    if not spot.enabled:
        print("FAIL: LiveSpotExecutor still disabled — check TRADING_MODE / keys")
        return 2

    # 不额外抬高名义门槛；只按交易所 LOT/MIN_NOTIONAL 过滤
    with db.session() as conn:
        closed, failed = spot.liquidate_exchange_free_assets(
            conn, min_notional_usdt=0.0
        )
    print(
        json.dumps(
            {
                "closed_n": len(closed),
                "failed_n": len(failed),
                "closed": [
                    {
                        "symbol": getattr(r, "symbol", None),
                        "cost_usdt": getattr(r, "cost_usdt", None),
                        "order_no": getattr(r, "order_no", None),
                    }
                    for r in closed[:40]
                ],
                "failed": failed[:40],
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )

    # Dust left after market sells → Convert Dust to BNB, then sell BNB
    # 注意：Binance Demo Trading（demo-api）不提供 /sapi/v1/asset/dust
    dust_assets = sorted(
        {
            str(row.get("symbol") or "").upper().removesuffix("USDT")
            for row in failed
            if "lot size" in str(row.get("error") or "")
            or "dust notional" in str(row.get("error") or "")
            or "Filter failure" in str(row.get("error") or "")
        }
        | {
            row["asset"]
            for row in _non_stable_balances(spot.client)
            if row["asset"] != "BNB"
        }
    )
    print("=== convert dust to BNB ===")
    print(json.dumps({"dust_assets_n": len(dust_assets), "sample": dust_assets[:20]}, ensure_ascii=False))
    dust_result = _try_dust_convert(spot.client, dust_assets)
    print(json.dumps(dust_result, ensure_ascii=False, indent=2, default=str))
    if isinstance(dust_result, dict) and dust_result.get("ok") is False:
        err = str(dust_result.get("error") or "")
        if "404" in err or "Not Found" in err:
            print(
                "NOTE: Convert Dust unavailable on this host "
                "(common on demo-api.binance.com). Sellable spot already cleared; "
                "remaining balances are sub-lot dust."
            )

    print("=== sell residual BNB (if any) ===")
    with db.session() as conn:
        closed2, failed2 = spot.liquidate_exchange_free_assets(
            conn, min_notional_usdt=0.0
        )
    print(
        json.dumps(
            {
                "closed_n": len(closed2),
                "failed_n": len(failed2),
                "closed": [
                    {
                        "symbol": getattr(r, "symbol", None),
                        "cost_usdt": getattr(r, "cost_usdt", None),
                        "order_no": getattr(r, "order_no", None),
                    }
                    for r in closed2[:20]
                ],
                "failed": failed2[:20],
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    )

    print("=== purge local spot tables/rows ===")
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    counts = {}
    for sql, key in (
        ("DELETE FROM positions WHERE LOWER(COALESCE(market,''))='spot'", "positions_spot"),
        ("DELETE FROM market_snapshots WHERE LOWER(COALESCE(market,''))='spot'", "market_snapshots_spot"),
        (
            "DELETE FROM runtime_state WHERE key LIKE 'venue_spot_basis:%'",
            "runtime_spot_keys",
        ),
        (
            "DELETE FROM account_snapshots WHERE LOWER(COALESCE(wallet,''))='spot'",
            "account_snapshots_spot",
        ),
    ):
        cur.execute(sql)
        counts[key] = cur.rowcount
    cur.execute(
        "DELETE FROM market_snapshots WHERE LOWER(COALESCE(exchange,'')) IN ('okx','bitget')"
    )
    counts["market_snapshots_okx_bitget"] = cur.rowcount
    conn.commit()
    print(json.dumps(counts, ensure_ascii=False, indent=2))

    try:
        non_usdt = _non_stable_balances(spot.client)
        print("=== remaining non-stable spot balances ===")
        print(f"n={len(non_usdt)}")
        for row in non_usdt[:40]:
            print(row)
    except Exception as exc:
        print("verify balances failed:", exc)

    print("=== done ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
