import asyncio
import json
import threading
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

import cache
import config
import db
import main
import service
from tests.conftest import DEFAULT_PRODUCT_PAYLOAD


def test_public_reads_execute_zero_db_queries(client: TestClient, make_product) -> None:
    """System | Cache & Resilience | Shopper browsing hits RAM, not DB | Keeps traffic spikes off Postgres"""
    beans = make_product(name="Burst Roast", category="beans", is_published=True)
    make_product(name="Burst Kettle", category="gear", is_published=True)

    queries: list[str] = []

    def _count_query(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        queries.append(statement)

    event.listen(db.engine, "before_cursor_execute", _count_query)
    try:
        assert client.get("/api/products").status_code == 200
        assert client.get("/api/products", params={"category": "beans"}).status_code == 200
        assert client.get(f"/api/products/{beans['id']}").status_code == 200
    finally:
        event.remove(db.engine, "before_cursor_execute", _count_query)

    assert queries == [], f"Public reads must not hit Postgres, saw: {queries}"


def test_concurrent_reads_during_admin_writes_stay_consistent(
    admin_client: TestClient,
    make_product,
) -> None:
    """System | Cache & Resilience | Safe browsing during live edits | Stops errors when edits & views overlap"""
    stable = make_product(name="Always Live Roast", is_published=True)
    toggled = make_product(name="Toggled Roast", is_published=True)

    stop = threading.Event()

    def _reader() -> int:
        reader_client = TestClient(main.app)
        completed = 0
        while not stop.is_set() or completed < 5:
            list_resp = reader_client.get("/api/products")
            assert list_resp.status_code == 200
            items = list_resp.json()
            assert isinstance(items, list)
            assert any(item["id"] == stable["id"] for item in items)

            detail_resp = reader_client.get(f"/api/products/{toggled['id']}")
            assert detail_resp.status_code in (200, 404)
            if detail_resp.status_code == 200:
                assert detail_resp.json()["id"] == toggled["id"]

            completed += 1
        return completed

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_reader) for _ in range(8)]
        try:
            for _ in range(16):
                resp = admin_client.patch(f"/api/admin/products/{toggled['id']}/publish")
                assert resp.status_code == 200
        finally:
            stop.set()

        total_reads = sum(f.result() for f in futures)

    assert total_reads >= 40


class _FailingSession:
    """Simulates a dropped Postgres connection on any Session DB operation."""

    def __getattr__(self, _name: str) -> Any:
        def _raise(*_args: Any, **_kwargs: Any) -> Any:
            raise OperationalError("SELECT 1", {}, Exception("PostgreSQL unreachable"))

        return _raise


def test_storefront_survives_db_outage_and_failed_admin_write_preserves_cache(
    client: TestClient,
    make_product,
) -> None:
    """System | Cache & Resilience | Shop stays up when DB drops | Keeps store open during a DB outage"""
    product = make_product(name="Outage-Resilient Roast", is_published=True)

    # Authenticate an admin client configured to return 5xx responses instead of raising.
    resilient_admin = TestClient(main.app, raise_server_exceptions=False)
    login = resilient_admin.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
    )
    assert login.status_code == 200

    original_override = main.app.dependency_overrides.get(db.get_db)

    def _broken_get_db() -> Generator[_FailingSession, None, None]:
        yield _FailingSession()

    main.app.dependency_overrides[db.get_db] = _broken_get_db
    try:
        list_resp = client.get("/api/products")
        assert list_resp.status_code == 200
        assert any(item["id"] == product["id"] for item in list_resp.json())

        detail_resp = client.get(f"/api/products/{product['id']}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["name"] == "Outage-Resilient Roast"

        # Standard admin write during DB outage must fail cleanly (500 now, 503 with Emergency Mode later)
        write_resp = resilient_admin.patch(f"/api/admin/products/{product['id']}/publish")
        assert write_resp.status_code >= 500

        # Cache must remain intact after the failed admin write.
        after_resp = client.get("/api/products")
        assert after_resp.status_code == 200
        assert any(item["id"] == product["id"] for item in after_resp.json())
    finally:
        if original_override is not None:
            main.app.dependency_overrides[db.get_db] = original_override
        else:
            main.app.dependency_overrides.pop(db.get_db, None)


class _ConnectedRequest:
    """Minimal Request double whose connection stays open for SSE unit tests."""

    async def is_disconnected(self) -> bool:
        return False


def test_sse_stream_and_catalog_version_notifications(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """System | Cache & Resilience | Live SSE pushes add/edit/remove versions | Updates open shopper tabs without refresh"""
    initial_resp = client.get("/api/products")
    assert initial_resp.status_code == 200
    v0 = int(initial_resp.headers["x-catalog-version"])

    # Ensure /api/products/events is registered ahead of /api/products/{product_id}.
    route_paths = [getattr(route, "path", None) for route in main.app.routes]
    assert route_paths.index("/api/products/events") < route_paths.index("/api/products/{product_id}")

    async def _run_sse_lifecycle() -> None:
        queries: list[str] = []

        def _count_query(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
            queries.append(statement)

        event.listen(db.engine, "before_cursor_execute", _count_query)
        resp = await service.store_service.stream_product_events(_ConnectedRequest())  # type: ignore[arg-type]
        assert resp.media_type == "text/event-stream"
        assert "no-cache" in resp.headers.get("cache-control", "")
        assert resp.headers.get("x-accel-buffering") == "no"

        iterator = aiter(resp.body_iterator)
        try:
            first_chunk = await asyncio.wait_for(anext(iterator), timeout=2.0)
            assert first_chunk == f"event: catalog\ndata: {json.dumps({'version': v0})}\n\n"
            assert queries == [], f"SSE handshake must not hit Postgres, saw: {queries}"
        finally:
            event.remove(db.engine, "before_cursor_execute", _count_query)

        try:
            # Draft creation must not bump the public catalog version or notify shoppers.
            await asyncio.to_thread(make_product, name="Hidden Draft Lot", is_published=False)
            assert cache.catalog_cache.version == v0

            async def _read_next() -> Any:
                return await anext(iterator)

            async def _next_version_during(action) -> int:
                next_chunk_task = asyncio.create_task(_read_next())
                await asyncio.sleep(0.02)
                await asyncio.to_thread(action)
                chunk = await asyncio.wait_for(next_chunk_task, timeout=2.0)
                assert isinstance(chunk, str) and chunk.startswith("event: catalog\ndata: ")
                data_line = chunk.splitlines()[1]
                return int(json.loads(data_line.removeprefix("data: "))["version"])

            # 1. Publishing a new product bumps version and wakes SSE subscribers.
            created_holder: dict[str, Any] = {}
            v1 = await _next_version_during(
                lambda: created_holder.update(make_product(name="Live SSE Roast", is_published=True))
            )
            assert v1 > v0
            after_add = client.get(f"/api/products?v={v1}")
            assert after_add.status_code == 200
            assert int(after_add.headers["x-catalog-version"]) == v1
            assert any(item["id"] == created_holder["id"] for item in after_add.json())

            # 2. Editing a published product bumps version and wakes SSE subscribers.
            v2 = await _next_version_during(
                lambda: admin_client.put(
                    f"/api/admin/products/{created_holder['id']}",
                    json={
                        **DEFAULT_PRODUCT_PAYLOAD,
                        "name": "Live SSE Roast v2",
                        "is_published": True,
                    },
                )
            )
            assert v2 > v1
            after_edit = client.get(f"/api/products/{created_holder['id']}?v={v2}")
            assert after_edit.status_code == 200
            assert after_edit.json()["name"] == "Live SSE Roast v2"

            # 3. Unpublishing hides the product, bumps version, and wakes SSE subscribers.
            v3 = await _next_version_during(
                lambda: admin_client.patch(f"/api/admin/products/{created_holder['id']}/publish")
            )
            assert v3 > v2
            after_remove = client.get(f"/api/products?v={v3}")
            assert after_remove.status_code == 200
            assert all(item["id"] != created_holder["id"] for item in after_remove.json())
            assert client.get(f"/api/products/{created_holder['id']}?v={v3}").status_code == 404
        finally:
            await iterator.aclose()  # type: ignore[attr-defined]

        assert cache.catalog_cache.subscriber_count == 0

    asyncio.run(_run_sse_lifecycle())
