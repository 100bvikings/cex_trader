#!/usr/bin/env python3
"""VPS 诊断：OKX/Bitget 为何不开仓（不打印密钥值）。"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path("/app")
for p in (Path("/app"), ROOT, Path.cwd()):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import yaml  # noqa: E402


def present(name: str) -> str:
    v = os.environ.get(name) or ""
    if not v.strip():
        return "MISSING"
    return f"set(len={len(v.strip())})"


def main() -> int:
    print("=== env key presence (no values) ===")
    for k in (
        "TRADING_MODE",
        "OKX_DEMO_API_KEY",
        "OKX_DEMO_API_SECRET",
        "OKX_DEMO_PASSPHRASE",
        "OKX_API_KEY",
        "OKX_API_SECRET",
        "OKX_PASSPHRASE",
        "BITGET_DEMO_API_KEY",
        "BITGET_DEMO_API_SECRET",
        "BITGET_DEMO_PASSPHRASE",
        "BITGET_API_KEY",
        "BITGET_API_SECRET",
        "BITGET_PASSPHRASE",
        "BINANCE_DEMO_API_KEY",
    ):
        print(f"  {k}={present(k)}")

    cfg_path = Path("/app/config.yaml")
    if not cfg_path.exists():
        cfg_path = Path("config.yaml")
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    ex = cfg.get("exchanges") or {}
    print("=== config exchanges ===")
    print(
        json.dumps(
            {
                "best_price": ex.get("best_price"),
                "open_on_all": ex.get("open_on_all"),
                "preference": ex.get("preference"),
                "okx": {
                    k: (ex.get("okx") or {}).get(k) for k in ("enabled", "demo", "base_url")
                },
                "bitget": {
                    k: (ex.get("bitget") or {}).get(k)
                    for k in ("enabled", "demo", "base_url")
                },
                "futures_paper_enabled": (
                    (cfg.get("trading") or {}).get("futures_paper") or {}
                ).get("enabled"),
                "trading_enabled": (cfg.get("trading") or {}).get("enabled"),
                "trading_mode": (cfg.get("trading") or {}).get("mode"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    from exchanges.factory import build_market_clients, build_trading_clients
    from exchanges.registry import fetch_venue_accounts

    markets = build_market_clients(cfg)
    traders = build_trading_clients(cfg)
    print("=== clients ===")
    print("  markets=", [e.value for e in markets])
    print("  traders=", [e.value for e in traders])
    for vid, client in traders.items():
        print(
            f"  trader {vid.value}: demo={getattr(client, 'demo', None)} "
            f"class={type(client).__name__}"
        )

    if not traders:
        print("ROOT_CAUSE_HINT: traders=[] — DEMO/Live key triplet missing or incomplete")

    print("=== venue accounts ===")
    for venue in ("okx", "bitget", "binance"):
        try:
            rows = fetch_venue_accounts(cfg, venue=venue)
            row = rows[0] if rows else {}
            print(
                json.dumps(
                    {
                        "venue": venue,
                        "connected": row.get("connected"),
                        "demo": row.get("demo"),
                        "error": row.get("error"),
                        "equity_usdt": row.get("equity_usdt"),
                        "spot_usdt": row.get("spot_usdt"),
                        "futures_usdt": row.get("futures_usdt"),
                        "balances_n": len(row.get("balances") or []),
                    },
                    ensure_ascii=False,
                )
            )
        except Exception as exc:
            print(f"  {venue} account fail: {exc}")

    from exchanges.types import ExchangeId, MarketKind

    print("=== non-stable spot balances (open holdings view) ===")
    for venue in ("okx", "bitget"):
        try:
            rows = fetch_venue_accounts(cfg, venue=venue)
            row = rows[0] if rows else {}
            bals = row.get("balances") or []
            non_stable = []
            for b in bals:
                asset = str(
                    (b.get("asset") if isinstance(b, dict) else getattr(b, "asset", ""))
                    or ""
                ).upper()
                if asset in ("USDT", "USDC", "USD", "BUSD", "FDUSD", "DAI", "TUSD", "USDT-M"):
                    continue
                free = float(
                    (b.get("free") if isinstance(b, dict) else getattr(b, "free", 0)) or 0
                )
                locked = float(
                    (b.get("locked") if isinstance(b, dict) else getattr(b, "locked", 0))
                    or 0
                )
                total = free + locked
                if total <= 0:
                    continue
                non_stable.append({"asset": asset, "total": total})
            print(f"  {venue}: n={len(non_stable)} {non_stable[:12]}")
        except Exception as exc:
            print(f"  {venue} balances fail: {exc}")

    db_path = Path("/app/data/trades.db")
    if not db_path.exists():
        db_path = Path("data/trades.db")
    print("=== db", db_path)
    if not db_path.exists():
        print("NO_DB")
        return 0

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    recent_bases: list[str] = []
    for r in conn.execute(
        """
        SELECT DISTINCT symbol
        FROM trade_records
        WHERE side IN ('buy','open_long','open_short')
          AND LOWER(COALESCE(exchange,'binance'))='binance'
        ORDER BY id DESC
        LIMIT 12
        """
    ):
        sym = str(r["symbol"] or "").upper()
        if sym.endswith("USDT"):
            recent_bases.append(sym[:-4])
    if "BTC" not in recent_bases:
        recent_bases.insert(0, "BTC")
    if "SKL" not in recent_bases:
        recent_bases.insert(0, "SKL")

    print("=== instrument/quote probe (recent binance opens) ===")
    print("  bases=", recent_bases)
    for vid, client in traders.items():
        mkt = getattr(client, "market", None) or markets.get(vid)
        if mkt is None:
            print(f"  {vid.value}: no market client")
            continue
        for base in recent_bases[:8]:
            try:
                cache = mkt._ensure_cache(MarketKind.SPOT)
                inst = cache.get(base.upper()) if isinstance(cache, dict) else None
                if not inst:
                    print(f"  {vid.value} {base}: NO_INSTRUMENT")
                    continue
                native = getattr(inst, "native_symbol", None) or getattr(
                    inst, "symbol", None
                )
                q = mkt.get_quote(MarketKind.SPOT, base.upper())
                ask = float(getattr(q, "buy_price", 0) or 0) if q else 0.0
                bid = float(getattr(q, "sell_price", 0) or 0) if q else 0.0
                print(
                    f"  {vid.value} {base}: native={native} ask={ask} bid={bid}"
                )
            except Exception as exc:
                print(f"  {vid.value} {base}: FAIL {exc}")

    print("=== trade_records by exchange/mode (opens) ===")
    for r in conn.execute(
        """
        SELECT LOWER(COALESCE(exchange,'binance')) AS exchange,
               mode, side, COUNT(*) AS n
        FROM trade_records
        WHERE side IN ('buy','open_long','open_short')
        GROUP BY 1,2,3
        ORDER BY n DESC
        """
    ):
        print(dict(r))
    print("=== venue / okx / bitget trades grouped ===")
    for r in conn.execute(
        """
        SELECT exchange, mode, side, alert_type, COUNT(*) n, MAX(signal_time) last_t
        FROM trade_records
        WHERE LOWER(COALESCE(mode,''))='venue'
           OR LOWER(COALESCE(exchange,'')) IN ('okx','bitget')
        GROUP BY 1,2,3,4
        ORDER BY last_t DESC
        LIMIT 40
        """
    ):
        print(dict(r))
    print("=== last 15 okx venue buys ===")
    for r in conn.execute(
        """
        SELECT id, signal_time, exchange, mode, side, symbol, alert_type,
               price, quantity, cost_usdt, exchange_order_id
        FROM trade_records
        WHERE LOWER(COALESCE(exchange,''))='okx'
          AND LOWER(COALESCE(mode,''))='venue'
          AND side='buy'
        ORDER BY id DESC LIMIT 8
        """
    ):
        print(dict(r))
    print("=== last 15 bitget trades (any) ===")
    for r in conn.execute(
        """
        SELECT id, signal_time, exchange, mode, side, symbol, alert_type,
               price, quantity, cost_usdt, exchange_order_id
        FROM trade_records
        WHERE LOWER(COALESCE(exchange,''))='bitget'
        ORDER BY id DESC LIMIT 15
        """
    ):
        print(dict(r))
    print("=== recent binance opens (contrast) ===")
    for r in conn.execute(
        """
        SELECT id, signal_time, exchange, mode, side, symbol, alert_type, cost_usdt
        FROM trade_records
        WHERE side IN ('buy','open_long','open_short')
          AND LOWER(COALESCE(exchange,'binance'))='binance'
        ORDER BY id DESC LIMIT 8
        """
    ):
        print(dict(r))

    # Summary hints for the human
    okx_buys = conn.execute(
        "SELECT COUNT(*) FROM trade_records WHERE LOWER(exchange)='okx' AND mode='venue' AND side='buy'"
    ).fetchone()[0]
    bitget_venue_buys = conn.execute(
        "SELECT COUNT(*) FROM trade_records WHERE LOWER(exchange)='bitget' AND mode='venue' AND side='buy'"
    ).fetchone()[0]
    print("=== ROOT_CAUSE_HINTS ===")
    print(f"  okx venue buys={okx_buys}")
    print(f"  bitget venue buys={bitget_venue_buys}")
    if okx_buys > 0 and bitget_venue_buys == 0:
        print(
            "  HINT: OKX is opening (mode=venue). Bitget has 0 venue buys — "
            "look at 'Venue BUY ... bitget failed' logs / NO_INSTRUMENT above."
        )
    if ExchangeId.BITGET not in traders:
        print("  HINT: Bitget trader missing — DEMO key triplet incomplete")
    if ExchangeId.OKX not in traders:
        print("  HINT: OKX trader missing — DEMO key triplet incomplete")
    print("=== done-py ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
