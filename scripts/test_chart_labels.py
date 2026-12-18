"""Smoke test for chart_labels CRUD on Database + API."""

from __future__ import annotations

import base64
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from analysis.db import Database
from api.app import create_app
from api.proxy_writes import is_write_route


def test_db() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(Path(tmp) / "test.db")
        with db._connect() as conn:
            lid = db.insert_chart_label(
                conn,
                {
                    "symbol": "btcusdt",
                    "market": "usdt_m",
                    "exchange": "binance",
                    "interval": "1h",
                    "bar_time": 1_700_000_000,
                    "price": 42000.5,
                    "side": "long",
                    "quality": "good",
                    "note": "test note",
                },
            )
            conn.commit()
            assert lid > 0
            row = db.get_chart_label(conn, lid)
            assert row is not None
            assert row["symbol"] == "BTCUSDT"
            assert row["side"] == "LONG"
            assert row["quality"] == "good"
            assert abs(float(row["price"]) - 42000.5) < 1e-9

            ok = db.update_chart_label(
                conn, lid, {"quality": "bad", "side": "SHORT", "note": "flipped"}
            )
            conn.commit()
            assert ok
            row = db.get_chart_label(conn, lid)
            assert row is not None
            assert row["quality"] == "bad"
            assert row["side"] == "SHORT"
            assert row["note"] == "flipped"

            rows = db.list_chart_labels(conn, symbol="BTCUSDT", quality="bad")
            assert len(rows) == 1
            assert db.count_chart_labels(conn, symbol="BTCUSDT") == 1

            assert db.delete_chart_label(conn, lid)
            conn.commit()
            assert db.get_chart_label(conn, lid) is None
            assert db.count_chart_labels(conn) == 0


def test_api() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "api.db")
        Database(db_path)
        cfg = {
            "runtime": {"db_path": db_path, "api_mode": "embedded"},
            "dashboard": {"auth": {"enabled": True, "username": "test", "password": "test"}},
            "binance": {
                "spot_base_url": "http://localhost",
                "futures_base_url": "http://localhost",
            },
        }
        auth = "Basic " + base64.b64encode(b"test:test").decode()
        with TestClient(create_app(cfg, read_only=False)) as client:
            client.headers["Authorization"] = auth
            bad = client.post(
                "/api/chart-labels",
                json={
                    "symbol": "ETHUSDT",
                    "interval": "15m",
                    "bar_time": 1_700_000_100,
                    "price": 2000,
                    "side": "FLAT",
                    "quality": "good",
                },
            )
            assert bad.status_code == 400

            created = client.post(
                "/api/chart-labels",
                json={
                    "symbol": "ethusdt",
                    "interval": "15m",
                    "bar_time": 1_700_000_100,
                    "price": 2000.25,
                    "side": "SHORT",
                    "quality": "good",
                    "note": "api",
                    "exchange": "binance",
                },
            )
            assert created.status_code == 200, created.text
            body = created.json()
            assert body["symbol"] == "ETHUSDT"
            assert body["side"] == "SHORT"
            lid = body["id"]

            listed = client.get("/api/chart-labels?symbol=ETHUSDT").json()
            assert listed["total"] == 1

            patched = client.patch(
                f"/api/chart-labels/{lid}",
                json={"quality": "bad", "note": "nope"},
            )
            assert patched.status_code == 200
            assert patched.json()["quality"] == "bad"

            deleted = client.delete(f"/api/chart-labels/{lid}")
            assert deleted.status_code == 200
            assert client.get("/api/chart-labels?symbol=ETHUSDT").json()["total"] == 0


def test_write_routes() -> None:
    assert is_write_route("POST", "/api/chart-labels")
    assert is_write_route("PATCH", "/api/chart-labels/12")
    assert is_write_route("DELETE", "/api/chart-labels/12")
    assert not is_write_route("GET", "/api/chart-labels")


def main() -> None:
    test_db()
    test_write_routes()
    test_api()
    print("ok: chart_labels CRUD + API")


if __name__ == "__main__":
    main()
