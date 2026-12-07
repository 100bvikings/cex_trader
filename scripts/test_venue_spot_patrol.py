"""OKX 等合成现货仓硬止损巡检。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.models import Candle
from core.scoring.engine import ScoringEngine
from core.sell_detector import SellDetector
from core.venue_spot_patrol import evaluate_venue_spot_hard_stops
from exchanges.types import ExchangeId, Instrument, MarketKind
from exchanges.venue_exec import place_venue_spot_market_sell, record_venue_fill_trade


def _candles(close: float, n: int = 40) -> list[Candle]:
    out: list[Candle] = []
    ts = 1_700_000_000_000
    for i in range(n):
        px = close * (0.99 + 0.01 * (i / n))
        out.append(
            Candle(
                open_time=ts + i * 900_000,
                open=px,
                high=px * 1.01,
                low=px * 0.99,
                close=close if i == n - 1 else px,
                volume=1000,
                close_time=ts + i * 900_000 + 899_000,
                quote_volume=1000,
                trades=10,
                taker_buy_volume=500,
                taker_buy_quote_volume=500,
            )
        )
    return out


def test_hard_stop_triggers_at_configured_pct() -> None:
    cfg = {
        "scoring": {"sell_risk": {"stop_loss_pct": 8, "hard_rules_override": True}},
        "trading": {"profit_management": {"spot": {"stop_loss_pct": 8}}},
    }
    det = SellDetector(cfg, ScoringEngine(cfg))
    positions = [
        {
            "symbol": "SAHARAUSDT",
            "entry_price": 1.0,
            "entry_cost_usdt": 100.0,
            "quantity": 100.0,
            "mark_price": 0.67,
            "peak_price": 1.0,
            "entry_time": "2026-01-01T00:00:00+00:00",
            "cost_source": "open24h",
        }
    ]
    hits = evaluate_venue_spot_hard_stops(
        venue="okx",
        positions=positions,
        sell_detector=det,
        fetch_candles=lambda _s: _candles(0.67),
        config=cfg,
        signal_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert len(hits) == 1
    assert hits[0].sell.alert_type == "SELL_STOP_LOSS"
    assert hits[0].pnl_pct <= -8


def test_seed_mark_near_flat_skipped() -> None:
    cfg = {
        "scoring": {"sell_risk": {"stop_loss_pct": 8}},
        "trading": {"profit_management": {"spot": {"stop_loss_pct": 8}}},
    }
    det = SellDetector(cfg, ScoringEngine(cfg))
    positions = [
        {
            "symbol": "ABCUSDT",
            "entry_price": 1.0,
            "quantity": 10,
            "mark_price": 1.001,
            "peak_price": 1.0,
            "entry_time": "2026-01-01T00:00:00+00:00",
            "cost_source": "seed_mark",
        }
    ]
    hits = evaluate_venue_spot_hard_stops(
        venue="okx",
        positions=positions,
        sell_detector=det,
        fetch_candles=lambda _s: _candles(1.001),
        config=cfg,
    )
    assert hits == []


def test_place_venue_spot_market_sell_wires_client() -> None:
    client = MagicMock()
    client.place_market_sell.return_value = {
        "fill": {
            "order_id": "1",
            "status": "filled",
            "quantity": 10.0,
            "price": 0.5,
            "cost_usdt": 5.0,
        }
    }
    out = place_venue_spot_market_sell(
        {ExchangeId.OKX: client},
        venue="okx",
        base="SAHARA",
        quantity=10.5,
    )
    client.place_market_sell.assert_called_once_with(
        market=MarketKind.SPOT, base="SAHARA", quantity=10.5
    )
    assert out["fill"]["order_id"] == "1"


def test_record_venue_fill_trade_sell_side() -> None:
    db = MagicMock()
    db.insert_trade.return_value = 42
    conn = MagicMock()
    tid, order_no = record_venue_fill_trade(
        db,
        conn,
        venue="okx",
        symbol="SAHARAUSDT",
        price=0.5,
        cost_usdt=5.0,
        quantity=10.0,
        signal_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
        alert_type="SELL_STOP_LOSS",
        alert_level="A",
        score=0.0,
        score_breakdown={"venue_stop": True},
        exchange_order_id="oid-1",
        side="sell",
    )
    assert tid == 42
    assert order_no.startswith("SELLSAHARAUSDT")
    row = db.insert_trade.call_args[0][1]
    assert row["side"] == "sell"
    assert row["exchange"] == "okx"


def test_bitget_place_market_sell_wires_and_quantizes() -> None:
    from exchanges.bitget_adapter import BitgetTradingClient

    market = MagicMock()
    market._ensure_cache.return_value = {
        "ABC": Instrument(
            exchange=ExchangeId.BITGET,
            market=MarketKind.SPOT,
            base="ABC",
            quote="USDT",
            native_symbol="ABCUSDT",
            min_size=1.0,
            size_step=1.0,
        )
    }
    quote = MagicMock()
    quote.sell_price = 2.0
    market.get_quote.return_value = quote
    client = BitgetTradingClient(
        api_key="k",
        api_secret="s",
        passphrase="p",
        demo=True,
        market_client=market,
    )
    client._request = MagicMock(return_value={"code": "00000", "data": {"orderId": "bg1"}})  # type: ignore[method-assign]
    client.wait_spot_fill = MagicMock(  # type: ignore[method-assign]
        return_value={
            "order_id": "bg1",
            "status": "filled",
            "quantity": 10.0,
            "price": 1.99,
            "cost_usdt": 19.9,
            "raw": {},
        }
    )
    out = client.place_market_sell(market=MarketKind.SPOT, base="ABC", quantity=10.7)
    body = client._request.call_args.kwargs["body_obj"]
    assert body["side"] == "sell"
    assert body["size"] == "10"
    assert float(body["price"]) < 2.0
    assert out["fill"]["order_id"] == "bg1"
    # venue_exec gate used by monitor
    assert callable(getattr(client, "place_market_sell", None))


def test_okx_place_market_sell_quantizes() -> None:
    from exchanges.okx_adapter import OkxTradingClient

    market = MagicMock()
    market._ensure_cache.return_value = {
        "SAHARA": Instrument(
            exchange=ExchangeId.OKX,
            market=MarketKind.SPOT,
            base="SAHARA",
            quote="USDT",
            native_symbol="SAHARA-USDT",
            min_size=1.0,
            size_step=1.0,
        )
    }
    client = OkxTradingClient(
        api_key="k",
        api_secret="s",
        passphrase="p",
        demo=True,
        market_client=market,
    )
    client._request = MagicMock(return_value={"data": [{"ordId": "99"}]})  # type: ignore[method-assign]
    client.get_spot_fills_history = MagicMock(  # type: ignore[method-assign]
        return_value=[
            {
                "ordId": "99",
                "fillPx": "0.5",
                "fillSz": "10",
            }
        ]
    )
    out = client.place_market_sell(market=MarketKind.SPOT, base="SAHARA", quantity=10.9)
    body = client._request.call_args.kwargs["body_obj"]
    assert body["side"] == "sell"
    assert body["sz"] == "10"
    assert out["fill"]["order_id"] == "99"
    assert out["fill"]["quantity"] == 10.0
    assert out["fill"]["cost_usdt"] == 5.0


if __name__ == "__main__":
    test_hard_stop_triggers_at_configured_pct()
    test_seed_mark_near_flat_skipped()
    test_place_venue_spot_market_sell_wires_client()
    test_record_venue_fill_trade_sell_side()
    test_bitget_place_market_sell_wires_and_quantizes()
    test_okx_place_market_sell_quantizes()
    print("ok")
