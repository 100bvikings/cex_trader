"""api 无 monitor_ref 时应直连交易所余额，而不是死守本地快照。"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.portfolio import exchange_cash_overrides  # noqa: E402


def main() -> None:
    cfg = {"trading": {"mode": "binance_demo"}}
    with patch(
        "trading.exchange_balances.fetch_exchange_wallets",
        return_value={"spot": 3500.25, "usdt_m": 200.0},
    ):
        spot, fut = exchange_cash_overrides(None, cfg)
    assert spot == 3500.25, spot
    assert fut == 200.0, fut

    # paper 模式不应直连
    spot2, fut2 = exchange_cash_overrides(None, {"trading": {"mode": "paper"}})
    assert spot2 is None and fut2 is None

    print("OK: exchange_cash_overrides falls back to direct Binance balances")


if __name__ == "__main__":
    main()
