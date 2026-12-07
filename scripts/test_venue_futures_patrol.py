"""OKX/Bitget 所内合约硬止损巡检。"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.venue_futures_patrol import evaluate_venue_futures_hard_stops
from exchanges.types import ExchangeId, Instrument, MarketKind
from exchanges.venue_exec import (
    list_venue_futures_positions,
    place_venue_futures_market_close,
    record_venue_futures_trade,
)


def test_long_hard_stop_triggers() -> None:
    cfg = {
        "scoring": {"sell_risk": {"stop_loss_pct": 4}},
        "trading": {"profit_management": {"futures": {"stop_loss_pct": 4}}},
    }
    hits = evaluate_venue_futures_hard_stops(
        venue="okx",
        positions=[
            {
                "symbol": "BTCUSDT",
                "position_side": "LONG",
                "entry_price": 100.0,
                "mark_price": 95.0,
                "quantity": 1.0,
                "close_size": 10.0,
            }
        ],
        config=cfg,
        signal_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
    )
    assert len(hits) == 1
    assert hits[0].sell.alert_type == "SELL_STOP_LOSS"
    assert hits[0].pnl_pct <= -4


def test_short_hard_stop_triggers() -> None:
    cfg = {"trading": {"profit_management": {"futures": {"stop_loss_pct": 4}}}}
    hits = evaluate_venue_futures_hard_stops(
        venue="bitget",
        positions=[
            {
                "symbol": "ETHUSDT",
                "position_side": "SHORT",
                "entry_price": 100.0,
                "mark_price": 105.0,
                "quantity": 2.0,
                "close_size": 2.0,
            }
        ],
        config=cfg,
    )
    assert len(hits) == 1
    assert hits[0].pnl_pct <= -4


def test_below_threshold_no_hit() -> None:
    cfg = {"trading": {"profit_management": {"futures": {"stop_loss_pct": 4}}}}
    hits = evaluate_venue_futures_hard_stops(
        venue="okx",
        positions=[
            {
                "symbol": "BTCUSDT",
                "position_side": "LONG",
                "entry_price": 100.0,
                "mark_price": 97.0,
                "quantity": 1.0,
                "close_size": 1.0,
            }
        ],
        config=cfg,
    )
    assert hits == []


def test_okx_close_body_hedge_long() -> None:
    from exchanges.okx_adapter import OkxTradingClient

    market = MagicMock()
    market._ensure_cache.return_value = {
        "BTC": Instrument(
            exchange=ExchangeId.OKX,
            market=MarketKind.USDT_M,
            base="BTC",
            quote="USDT",
            native_symbol="BTC-USDT-SWAP",
            ct_val=0.01,
            min_size=1.0,
            size_step=1.0,
        )
    }
    q = MagicMock()
    q.last = 50000.0
    market.get_quote.return_value = q
    client = OkxTradingClient(
        api_key="k", api_secret="s", passphrase="p", demo=True, market_client=market
    )
    client._request = MagicMock(return_value={"data": [{"ordId": "c1"}]})  # type: ignore[method-assign]
    out = client.place_futures_market_close(
        base="BTC", side="LONG", size=3.7, mgn_mode="isolated"
    )
    body = client._request.call_args.kwargs["body_obj"]
    assert body["side"] == "sell"
    assert body["posSide"] == "long"
    assert body["sz"] == "3"
    assert out["fill"]["order_id"] == "c1"


def test_bitget_close_body_hedge_long_is_buy_close() -> None:
    from exchanges.bitget_adapter import BitgetTradingClient

    market = MagicMock()
    market._ensure_cache.return_value = {
        "BTC": Instrument(
            exchange=ExchangeId.BITGET,
            market=MarketKind.USDT_M,
            base="BTC",
            quote="USDT",
            native_symbol="BTCUSDT",
            ct_val=0.001,
            min_size=0.001,
            size_step=0.001,
        )
    }
    client = BitgetTradingClient(
        api_key="k", api_secret="s", passphrase="p", demo=True, market_client=market
    )
    client._request = MagicMock(return_value={"code": "00000", "data": {"orderId": "bgc1"}})  # type: ignore[method-assign]
    client.wait_futures_fill = MagicMock(  # type: ignore[method-assign]
        return_value={
            "order_id": "bgc1",
            "status": "filled",
            "quantity": 0.01,
            "price": 50000,
            "cost_usdt": 500,
            "raw": {},
        }
    )
    out = client.place_futures_market_close(base="BTC", side="LONG", size=0.01)
    body = client._request.call_args.kwargs["body_obj"]
    assert body["tradeSide"] == "close"
    assert body["side"] == "buy"  # Bitget hedge 平多 = buy+close
    assert out["fill"]["order_id"] == "bgc1"


def test_okx_list_positions_normalizes() -> None:
    from exchanges.okx_adapter import OkxTradingClient

    market = MagicMock()
    market._ensure_cache.return_value = {
        "BTC": Instrument(
            exchange=ExchangeId.OKX,
            market=MarketKind.USDT_M,
            base="BTC",
            quote="USDT",
            native_symbol="BTC-USDT-SWAP",
            ct_val=0.01,
        )
    }
    client = OkxTradingClient(
        api_key="k", api_secret="s", passphrase="p", demo=True, market_client=market
    )
    client._request = MagicMock(  # type: ignore[method-assign]
        return_value={
            "data": [
                {
                    "instId": "BTC-USDT-SWAP",
                    "posSide": "long",
                    "pos": "2",
                    "avgPx": "50000",
                    "markPx": "48000",
                    "mgnMode": "isolated",
                    "cTime": "1700000000000",
                },
                {"instId": "ETH-USDT-SWAP", "posSide": "long", "pos": "0"},
            ]
        }
    )
    rows = client.list_futures_positions()
    assert len(rows) == 1
    assert rows[0]["symbol"] == "BTCUSDT"
    assert rows[0]["position_side"] == "LONG"
    assert rows[0]["close_size"] == 2.0
    assert rows[0]["quantity"] == 0.02


def test_venue_exec_close_and_list_wiring() -> None:
    client = MagicMock()
    client.list_futures_positions.return_value = [{"symbol": "BTCUSDT"}]
    client.place_futures_market_close.return_value = {"fill": {"order_id": "1"}}
    traders = {ExchangeId.OKX: client}
    assert list_venue_futures_positions(traders, venue="okx")[0]["symbol"] == "BTCUSDT"
    place_venue_futures_market_close(
        traders, venue="okx", base="BTC", side="SHORT", size=1.5, mgn_mode="isolated"
    )
    client.place_futures_market_close.assert_called_once_with(
        base="BTC", side="SHORT", size=1.5, mgn_mode="isolated"
    )


def test_record_close_side() -> None:
    db = MagicMock()
    db.insert_trade.return_value = 7
    tid, order_no = record_venue_futures_trade(
        db,
        MagicMock(),
        venue="okx",
        symbol="BTCUSDT",
        side="LONG",
        price=1,
        cost_usdt=10,
        quantity=1,
        signal_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
        alert_type="SELL_STOP_LOSS",
        alert_level="A",
        score=0,
        score_breakdown={},
        exchange_order_id="x",
        action="close",
    )
    assert tid == 7
    assert order_no.startswith("CLOSE_LONGBTCUSDT") or order_no.startswith("CLOSE_LONG")
    assert db.insert_trade.call_args[0][1]["side"] == "close_long"


if __name__ == "__main__":
    test_long_hard_stop_triggers()
    test_short_hard_stop_triggers()
    test_below_threshold_no_hit()
    test_okx_close_body_hedge_long()
    test_bitget_close_body_hedge_long_is_buy_close()
    test_okx_list_positions_normalizes()
    test_venue_exec_close_and_list_wiring()
    test_record_close_side()
    print("ok")
