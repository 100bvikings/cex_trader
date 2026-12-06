"""币安合约开仓：marginType Demo 400 不阻断；数量按 LOT_SIZE 取整。"""

from __future__ import annotations

from trading.live_futures import LiveFuturesExecutor


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.api_key = "k"
        self.api_secret = "s"
        self.base_url = "https://demo-fapi.binance.com"

    def request(self, method, path, params=None, *, signed=False):
        self.calls.append((method, path))
        if path == "/fapi/v1/marginType":
            raise RuntimeError(
                '400 Bad Request: {"code":-4048,"msg":"Margin type cannot be changed"}'
            )
        if path == "/fapi/v1/exchangeInfo":
            return {
                "symbols": [
                    {
                        "symbol": "BLESSUSDT",
                        "filters": [
                            {"filterType": "LOT_SIZE", "stepSize": "1", "minQty": "1"},
                            {"filterType": "MIN_NOTIONAL", "notional": "5"},
                        ],
                    }
                ]
            }
        if path == "/fapi/v1/leverage":
            return {"leverage": 5}
        raise AssertionError(f"unexpected {method} {path}")


def _bare_executor() -> LiveFuturesExecutor:
    fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
    fut.margin_type = "ISOLATED"
    fut._client = _FakeClient()
    return fut


def test_set_margin_type_soft_fail() -> None:
    fut = _bare_executor()
    out = fut.set_margin_type("BLESSUSDT")
    assert out.get("msg") == "ignored"


def test_floor_and_market_qty() -> None:
    fut = _bare_executor()
    assert LiveFuturesExecutor._floor_to_step(65835.64526174, 1.0) == 65835.0
    q = fut._market_qty("BLESSUSDT", 65835.64526174, price=0.015)
    assert q == 65835.0


if __name__ == "__main__":
    test_set_margin_type_soft_fail()
    test_floor_and_market_qty()
    print("ok")
