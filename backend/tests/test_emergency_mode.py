import asyncio
import json
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.exc import InterfaceError, OperationalError

import db
import main
import service
from tests.conftest import DEFAULT_PRODUCT_PAYLOAD


class _FailingSession:
    """Simulates a dropped PostgreSQL connection on any Session DB operation."""

    def __init__(self, exc: Exception | None = None) -> None:
        self._exc = exc or OperationalError("SELECT 1", {}, Exception("PostgreSQL unreachable"))

    def __getattr__(self, _name: str) -> Any:
        def _raise(*_args: Any, **_kwargs: Any) -> Any:
            raise self._exc

        return _raise


class _ConnectedRequest:
    """Minimal Request double whose connection stays open for SSE tests."""

    async def is_disconnected(self) -> bool:
        return False


@contextmanager
def _simulate_db_outage(exc: Exception | None = None) -> Generator[None, None, None]:
    original_override = main.app.dependency_overrides.get(db.get_db)

    def _broken_get_db() -> Generator[_FailingSession, None, None]:
        yield _FailingSession(exc)

    main.app.dependency_overrides[db.get_db] = _broken_get_db
    try:
        yield
    finally:
        if original_override is not None:
            main.app.dependency_overrides[db.get_db] = original_override
        else:
            main.app.dependency_overrides.pop(db.get_db, None)


def test_manager_can_delete_product(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Products | Delete removes item from DB & shop | Lets staff permanently remove a SKU"""
    product = make_product(name="Discontinued Blend", is_published=True)
    assert client.get(f"/api/products/{product['id']}").status_code == 200

    del_resp = admin_client.delete(f"/api/admin/products/{product['id']}")
    assert del_resp.status_code == 204
    assert client.get(f"/api/products/{product['id']}").status_code == 404
    assert all(p["id"] != product["id"] for p in admin_client.get("/api/admin/products").json())
    assert admin_client.delete("/api/admin/products/999999").status_code == 404


def test_admin_write_during_db_outage_returns_503_for_emergency_popup(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Emergency Mode | Outage write returns 503 for popup | Prompts cancel vs stop shop safely"""
    product = make_product(name="Live Roast", is_published=True)

    with _simulate_db_outage():
        # Storefront stays 200 OK while admin is idle.
        assert client.get("/api/products").status_code == 200

        for resp in (
            admin_client.post("/api/admin/products", json=DEFAULT_PRODUCT_PAYLOAD),
            admin_client.put(f"/api/admin/products/{product['id']}", json=DEFAULT_PRODUCT_PAYLOAD),
            admin_client.patch(f"/api/admin/products/{product['id']}/publish"),
            admin_client.delete(f"/api/admin/products/{product['id']}"),
        ):
            assert resp.status_code == 503
            body = resp.json()
            assert body["code"] == "DB_UNAVAILABLE"
            assert body["emergency_mode"] is True

        # Choosing Cancel leaves the cached storefront completely untouched.
        after = client.get(f"/api/products/{product['id']}")
        assert after.status_code == 200
        assert after.json()["name"] == "Live Roast"

    # InterfaceError (closed psycopg3 connection) must also trigger 503 DB_UNAVAILABLE, not 500.
    with _simulate_db_outage(InterfaceError("SELECT 1", {}, Exception("Connection closed"))):
        resp = admin_client.patch(f"/api/admin/products/{product['id']}/publish")
        assert resp.status_code == 503
        assert resp.json()["code"] == "DB_UNAVAILABLE"


def test_admin_catalog_reads_fallback_to_cache_during_db_outage(
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Emergency Mode | Admin reads fallback to cache on outage | Keeps admin panel usable when DB drops"""
    sup = admin_client.post("/api/admin/suppliers", json={"name": "Outage Fallback Farms"})
    assert sup.status_code == 201
    product = make_product(name="Cached Admin Item", supplier_id=sup.json()["id"], is_published=True)

    with _simulate_db_outage():
        prod_resp = admin_client.get("/api/admin/products")
        assert prod_resp.status_code == 200
        assert prod_resp.headers.get("x-emergency-cached") == "1"
        assert any(p["id"] == product["id"] for p in prod_resp.json())

        sup_resp = admin_client.get("/api/admin/suppliers")
        assert sup_resp.status_code == 200
        assert sup_resp.headers.get("x-emergency-cached") == "1"
        assert any(s["name"] == "Outage Fallback Farms" for s in sup_resp.json())


def test_manager_can_terminate_and_restore_app_during_db_outage(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Emergency Mode | Admin terminates app & restores online | Blocks anonymous access & stops shop on outage"""
    product = make_product(name="Emergency Target Roast", is_published=True)

    # Anonymous callers must never be allowed to inspect or terminate the app.
    assert client.get("/api/admin/emergency/status").status_code == 401
    assert client.post("/api/admin/emergency/terminate").status_code == 401
    assert client.post("/api/admin/emergency/restore").status_code == 401

    with _simulate_db_outage():
        # Admin tries to delete during DB outage -> gets 503 prompt, then terminates the app.
        blocked_write = admin_client.delete(f"/api/admin/products/{product['id']}")
        assert blocked_write.status_code == 503
        assert blocked_write.json()["code"] == "DB_UNAVAILABLE"

        term_resp = admin_client.post("/api/admin/emergency/terminate")
        assert term_resp.status_code == 200
        assert term_resp.json() == {"site_offline": True}

        status_resp = admin_client.get("/api/admin/emergency/status")
        assert status_resp.status_code == 200
        assert status_resp.json() == {"site_offline": True}

        # Shoppers immediately stop getting cached products and see Site Offline (503).
        list_offline = client.get("/api/products")
        detail_offline = client.get(f"/api/products/{product['id']}")
        assert list_offline.status_code == 503
        assert detail_offline.status_code == 503
        assert list_offline.json()["code"] == "SITE_OFFLINE"
        assert detail_offline.json()["code"] == "SITE_OFFLINE"
        assert "no-store" in list_offline.headers.get("cache-control", "")

        # Manager can still restore from cached view even while DB is down.
        restore_outage = admin_client.post("/api/admin/emergency/restore")
        assert restore_outage.status_code == 200
        assert restore_outage.json() == {"site_offline": False}
        assert client.get("/api/products").status_code == 200

        # Terminate again so we also verify clean restore once DB is back online.
        assert admin_client.post("/api/admin/emergency/terminate").status_code == 200
        assert client.get("/api/products").status_code == 503

    restore_live = admin_client.post("/api/admin/emergency/restore")
    assert restore_live.status_code == 200
    assert restore_live.json() == {"site_offline": False}
    assert client.get(f"/api/products/{product['id']}").status_code == 200


def test_emergency_terminate_takes_storefront_offline_and_restore_recovers(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """System | Emergency Mode | Stop shop blocks cache & pushes offline | Shows Site Offline page until restored"""
    product = make_product(name="Storefront Coffee", is_published=True)

    async def _verify_sse_offline_and_restore() -> None:
        resp = await service.store_service.stream_product_events(_ConnectedRequest())  # type: ignore[arg-type]
        iterator = aiter(resp.body_iterator)

        async def _read_next() -> Any:
            return await anext(iterator)

        try:
            first = await asyncio.wait_for(_read_next(), timeout=2.0)
            assert isinstance(first, str) and first.startswith("event: catalog\n")

            next_task = asyncio.create_task(_read_next())
            await asyncio.sleep(0.02)
            term = await asyncio.to_thread(admin_client.post, "/api/admin/emergency/terminate")
            assert term.status_code == 200
            assert term.json()["site_offline"] is True

            offline_event = await asyncio.wait_for(next_task, timeout=2.0)
            assert offline_event == f"event: status\ndata: {json.dumps({'offline': True})}\n\n"

            for url in ("/api/products", "/api/products?category=beans", f"/api/products/{product['id']}"):
                blocked = client.get(url)
                assert blocked.status_code == 503
                assert blocked.json()["code"] == "SITE_OFFLINE"
                assert "no-store" in blocked.headers.get("cache-control", "")

            restore_task = asyncio.create_task(_read_next())
            await asyncio.sleep(0.02)
            restored = await asyncio.to_thread(admin_client.post, "/api/admin/emergency/restore")
            assert restored.status_code == 200
            assert restored.json()["site_offline"] is False

            online_event = await asyncio.wait_for(restore_task, timeout=2.0)
            assert online_event == f"event: status\ndata: {json.dumps({'offline': False})}\n\n"

            assert client.get("/api/products").status_code == 200
            assert client.get(f"/api/products/{product['id']}").status_code == 200
        finally:
            await iterator.aclose()  # type: ignore[attr-defined]

    asyncio.run(_verify_sse_offline_and_restore())
