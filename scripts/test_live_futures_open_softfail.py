"""币安合约开仓：marginType Demo 400 不阻断；数量按 LOT_SIZE + quantityPrecision 取整。"""

from __future__ import annotations

from trading.live_futures import LiveFuturesExecutor


class _FakeClient:
    def __init__(self, *, step: str = "1", qp: int = 0, market_step: str | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.api_key = "k"
        self.api_secret = "s"
        self.base_url = "https://demo-fapi.binance.com"
        self.step = step
        self.qp = qp
        self.market_step = market_step

    def request(self, method, path, params=None, *, signed=False):
        self.calls.append((method, path))
        if path == "/fapi/v1/marginType":
            raise RuntimeError(
                '400 Bad Request: {"code":-4048,"msg":"Margin type cannot be changed"}'
            )
        if path == "/fapi/v1/exchangeInfo":
            filters = [
                {"filterType": "LOT_SIZE", "stepSize": self.step, "minQty": self.step},
                {"filterType": "MIN_NOTIONAL", "notional": "5"},
            ]
            if self.market_step is not None:
                filters.append(
                    {
                        "filterType": "MARKET_LOT_SIZE",
                        "stepSize": self.market_step,
                        "minQty": self.market_step,
                    }
                )
            # 模拟 Demo 有时返回全市场列表：必须按 symbol 精确匹配
            return {
                "symbols": [
                    {
                        "symbol": "BTCUSDT",
                        "quantityPrecision": 3,
                        "filters": [
                            {
                                "filterType": "LOT_SIZE",
                                "stepSize": "0.001",
                                "minQty": "0.001",
                            }
                        ],
                    },
                    {
                        "symbol": "WOOUSDT",
                        "quantityPrecision": self.qp,
                        "filters": filters,
                    },
                ]
            }
        if path == "/fapi/v1/leverage":
            return {"leverage": 5}
        raise AssertionError(f"unexpected {method} {path}")


def _bare_executor(**client_kw) -> LiveFuturesExecutor:
    fut = LiveFuturesExecutor.__new__(LiveFuturesExecutor)
    fut.margin_type = "ISOLATED"
    fut.enabled = True
    fut._client = _FakeClient(**client_kw)
    fut._lot_filter_cache = {}
    return fut


def test_set_margin_type_soft_fail() -> None:
    fut = _bare_executor()
    out = fut.set_margin_type("WOOUSDT")
    assert out.get("msg") == "ignored"


def test_floor_and_market_qty_integer_step() -> None:
    fut = _bare_executor(step="1", qp=0)
    assert LiveFuturesExecutor._floor_to_step(65835.64526174, 1.0) == 65835.0
    q = fut._market_qty("WOOUSDT", 1069.5674, price=0.09)
    assert q == 1069.0
    assert fut._fmt_qty(q, step=1.0, precision=0) == "1069"


def test_quantity_precision_beats_fine_step() -> None:
    """step 很细但 quantityPrecision=0 → 必须整数量，避免 -1111。"""
    fut = _bare_executor(step="0.0001", qp=0)
    q = fut._market_qty("WOOUSDT", 11188.0363, price=0.05)
    assert q == 11188.0
    qty_str = fut._fmt_qty(q, step=0.0001, precision=0)
    assert qty_str == "11188"
    assert "." not in qty_str


def test_market_lot_size_coarser() -> None:
    fut = _bare_executor(step="0.001", qp=3, market_step="1")
    q = fut._market_qty("WOOUSDT", 1234.567, price=1.0)
    assert q == 1234.0


def test_symbol_match_not_first_row() -> None:
    fut = _bare_executor(step="1", qp=0)
    filt = fut._futures_lot_filters("WOOUSDT")
    assert float(filt["step"]) == 1.0
    assert filt["quantity_precision"] == 0


if __name__ == "__main__":
    test_set_margin_type_soft_fail()
    test_floor_and_market_qty_integer_step()
    test_quantity_precision_beats_fine_step()
    test_market_lot_size_coarser()
    test_symbol_match_not_first_row()
    print("ok")
