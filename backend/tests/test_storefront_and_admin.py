import re
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection
from sqlalchemy.orm import Session

import cache
import config
import main
import seed
from tests.conftest import (
    DEFAULT_PRODUCT_PAYLOAD,
    INTERNAL_FORBIDDEN_FIELDS,
    PUBLIC_REQUIRED_FIELDS,
)


def test_seed_populates_all_categories_idempotently(
    isolated_db: Connection,
    client: TestClient,
    admin_client: TestClient,
) -> None:
    """System | Startup | Seeds starter catalog once only | Avoids empty shop or duplicate items"""
    with Session(
        bind=isolated_db,
        autoflush=False,
        autocommit=False,
        join_transaction_mode="create_savepoint",
    ) as db_session:
        first_seeded = seed.seed_products_if_empty(db_session)
        cache.catalog_cache.refresh(db_session)
        second_seeded = seed.seed_products_if_empty(db_session)

    assert first_seeded > 0
    assert second_seeded == 0

    public_products = client.get("/api/products").json()
    admin_products = admin_client.get("/api/admin/products").json()

    assert public_products
    assert {item["category"] for item in public_products} == {"beans", "gear", "gifts"}
    assert len(admin_products) > len(public_products)


def test_shopper_browses_only_published_and_filters_by_category(
    client: TestClient,
    make_product,
) -> None:
    """Client | Browsing | Shows live items & category filters | Hides unfinished drafts from shoppers"""
    beans = make_product(name="Kenya Nyeri", category="beans", is_published=True)
    gear = make_product(name="Ceramic Dripper", category="gear", is_published=True)
    gifts = make_product(name="Tasting Box", category="gifts", is_published=True)
    draft = make_product(name="Unreleased Micro-Lot", category="beans", is_published=False)

    all_resp = client.get("/api/products")
    assert all_resp.status_code == 200
    all_items = all_resp.json()
    assert {item["id"] for item in all_items} == {beans["id"], gear["id"], gifts["id"]}
    for item in all_items:
        assert PUBLIC_REQUIRED_FIELDS <= item.keys()

    for expected in (beans, gear, gifts):
        filtered = client.get("/api/products", params={"category": expected["category"]})
        assert filtered.status_code == 200
        assert [item["id"] for item in filtered.json()] == [expected["id"]]

    detail_resp = client.get(f"/api/products/{beans['id']}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["name"] == beans["name"]
    assert detail["price_cents"] == beans["price_cents"]
    assert PUBLIC_REQUIRED_FIELDS <= detail.keys()

    assert client.get(f"/api/products/{draft['id']}").status_code == 404


def test_public_endpoints_never_leak_internal_fields(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """Client | Data Privacy | Public API hides internal fields | Protects costs, suppliers & private notes"""
    supplier_resp = admin_client.post("/api/admin/suppliers", json={"name": "Secret Roastery Co."})
    assert supplier_resp.status_code == 201
    supplier_id = supplier_resp.json()["id"]

    secret_note = "CONFIDENTIAL-SUPPLIER-MARGIN-42"
    product = make_product(
        name="Public Espresso",
        is_published=True,
        cost_cents=777,
        supplier_id=supplier_id,
        private_note=secret_note,
    )

    for url in ("/api/products", f"/api/products/{product['id']}"):
        resp = client.get(url)
        assert resp.status_code == 200
        assert secret_note not in resp.text
        assert "Secret Roastery Co." not in resp.text
        payload = resp.json()
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            assert INTERNAL_FORBIDDEN_FIELDS.isdisjoint(item.keys())


def test_public_product_dto_excludes_internal_fields() -> None:
    """Client | Data Privacy | Public schema has no private fields | Blocks accidental data leaks in code"""
    from models.dtos import ProductSimpleDto

    public_fields = set(ProductSimpleDto.model_fields.keys())
    assert PUBLIC_REQUIRED_FIELDS.issubset(public_fields)
    assert public_fields.isdisjoint(INTERNAL_FORBIDDEN_FIELDS)
    assert "is_published" not in public_fields


def test_admin_auth_contract_and_access_control() -> None:
    """Manager | Auth | Requires login & honors logout | Blocks outsiders from manager tools"""
    anon = TestClient(main.app)

    assert anon.get("/api/admin/products").status_code == 401
    assert anon.post("/api/admin/products", json=DEFAULT_PRODUCT_PAYLOAD).status_code == 401
    assert anon.put("/api/admin/products/1", json=DEFAULT_PRODUCT_PAYLOAD).status_code == 401
    assert anon.patch("/api/admin/products/1/publish").status_code == 401
    assert anon.get("/api/admin/suppliers").status_code == 401

    bad_pw = anon.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": "wrong-password"},
    )
    assert bad_pw.status_code == 401

    bad_email = anon.post(
        "/api/admin/login",
        json={"email": "nobody@cornerroast.com", "password": config.ADMIN_PASSWORD},
    )
    assert bad_email.status_code == 401

    ok_login = anon.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
    )
    assert ok_login.status_code == 200
    assert anon.get("/api/admin/products").status_code == 200

    logout = anon.post("/api/admin/logout")
    assert logout.status_code == 200
    assert anon.get("/api/admin/products").status_code == 401


def test_admin_session_rejects_forged_revoked_and_expired_tokens() -> None:
    """Manager | Auth | Rejects forged, revoked & expired tokens | Stops cookie forgery and replay after logout"""
    import service

    # Forged legacy static cookie or arbitrary token must be rejected.
    forged = TestClient(main.app, cookies={"admin_session": "1"})
    assert forged.get("/api/admin/products").status_code == 401
    forged_random = TestClient(main.app, cookies={"admin_session": "not-a-real-session-token"})
    assert forged_random.get("/api/admin/products").status_code == 401

    # Login issues a random high-entropy token (not "1"), distinct on each login.
    session_a = TestClient(main.app)
    login_a = session_a.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
    )
    assert login_a.status_code == 200
    token_a = session_a.cookies.get("admin_session")
    assert token_a is not None and token_a != "1" and len(token_a) >= 32

    session_b = TestClient(main.app)
    login_b = session_b.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
    )
    assert login_b.status_code == 200
    token_b = session_b.cookies.get("admin_session")
    assert token_b is not None and token_b != token_a

    # Replaying a captured cookie after logout must fail (server-side revocation).
    assert session_a.post("/api/admin/logout").status_code == 200
    replayed = TestClient(main.app, cookies={"admin_session": token_a})
    assert replayed.get("/api/admin/products").status_code == 401
    # Logging out session A must not break session B.
    assert session_b.get("/api/admin/products").status_code == 200
    assert session_b.post("/api/admin/logout").status_code == 200

    # Expired session tokens must fail validation automatically.
    short_store = service.AdminSessionStore(ttl_seconds=0.01)
    short_token = short_store.create()
    assert short_store.validate(short_token) is True
    time.sleep(0.02)
    assert short_store.validate(short_token) is False

    # Session cap evicts the oldest token to bound memory.
    capped_store = service.AdminSessionStore(ttl_seconds=60.0, max_sessions=2)
    t1 = capped_store.create()
    t2 = capped_store.create()
    t3 = capped_store.create()
    assert capped_store.validate(t1) is False
    assert capped_store.validate(t2) is True
    assert capped_store.validate(t3) is True


def test_manager_lifecycle_and_read_your_own_writes(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Products | Create drafts, edit & publish live | Verifies core daily catalog workflow"""
    s1 = admin_client.post("/api/admin/suppliers", json={"name": "Andean Direct"})
    s2 = admin_client.post("/api/admin/suppliers", json={"name": "andean direct"})
    assert s1.status_code == 201 and s2.status_code == 201
    assert s1.json()["id"] == s2.json()["id"]
    supplier_id = s1.json()["id"]

    created = make_product(
        name="Draft Honey Process",
        is_published=False,
        cost_cents=850,
        supplier_id=supplier_id,
        private_note="Hold until cupping score arrives",
    )

    admin_list = admin_client.get("/api/admin/products").json()
    match = next(p for p in admin_list if p["id"] == created["id"])
    assert match["is_published"] is False
    assert match["cost_cents"] == 850
    assert match["supplier"]["id"] == supplier_id
    assert match["private_note"] == "Hold until cupping score arrives"
    assert client.get(f"/api/products/{created['id']}").status_code == 404

    updated_payload = {
        **DEFAULT_PRODUCT_PAYLOAD,
        "name": "Published Honey Process",
        "price_cents": 2450,
        "is_published": True,
        "cost_cents": 890,
        "supplier_id": supplier_id,
        "private_note": "Approved for launch",
    }
    update_resp = admin_client.put(f"/api/admin/products/{created['id']}", json=updated_payload)
    assert update_resp.status_code == 200
    assert update_resp.json()["name"] == "Published Honey Process"
    assert update_resp.json()["private_note"] == "Approved for launch"

    public_resp = client.get(f"/api/products/{created['id']}")
    assert public_resp.status_code == 200
    assert public_resp.json()["name"] == "Published Honey Process"
    assert public_resp.json()["price_cents"] == 2450


def test_removal_sla_immediate_unpublish_and_cache_header(
    client: TestClient,
    admin_client: TestClient,
    make_product,
    request: pytest.FixtureRequest,
) -> None:
    """System | Cache & Resilience | Unpublish hides fast (<= 5s cache) | Meets 5s SLA for urgent removals"""
    product = make_product(name="Recalled Lot", is_published=True)

    before_list = client.get("/api/products")
    before_detail = client.get(f"/api/products/{product['id']}")
    assert before_list.status_code == 200
    assert before_detail.status_code == 200

    for resp in (before_list, before_detail):
        cache_control = resp.headers.get("cache-control", "")
        match = re.search(r"max-age=(\d+)", cache_control)
        assert match is not None, f"Missing max-age in Cache-Control: {cache_control!r}"
        assert int(match.group(1)) <= 5, f"max-age exceeds 5s removal SLA: {cache_control!r}"

    t0 = time.perf_counter()
    toggle = admin_client.patch(f"/api/admin/products/{product['id']}/publish")
    assert toggle.status_code == 200
    assert toggle.json()["is_published"] is False

    after_ids = [item["id"] for item in client.get("/api/products").json()]
    detail_after = client.get(f"/api/products/{product['id']}")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    request.config._test_metric_times[request.node.nodeid] = f"{elapsed_ms:.1f}ms"  # type: ignore[attr-defined]

    assert product["id"] not in after_ids
    assert detail_after.status_code == 404


def test_shopper_edge_cases_empty_and_invalid_filters(
    client: TestClient,
    make_product,
) -> None:
    """Client | Browsing | Handles empty filters & bad links | Stops crashes on typos or missing pages"""
    make_product(name="Only Beans Live", category="beans", is_published=True)

    empty_cat = client.get("/api/products", params={"category": "gifts"})
    assert empty_cat.status_code == 200
    assert empty_cat.json() == []

    assert client.get("/api/products", params={"category": "snacks"}).status_code == 422
    assert client.get("/api/products/999999").status_code == 404
    assert client.get("/api/nonexistent-endpoint").status_code == 404


def test_admin_login_normalizes_email_but_not_password() -> None:
    """Manager | Auth | Email case-free, password exact | Eases login without weakening security"""
    anon = TestClient(main.app)

    padded_pw = anon.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": f" {config.ADMIN_PASSWORD} "},
    )
    assert padded_pw.status_code == 401

    normalized_email = anon.post(
        "/api/admin/login",
        json={"email": f"  {config.ADMIN_EMAIL.upper()}  ", "password": config.ADMIN_PASSWORD},
    )
    assert normalized_email.status_code == 200
    assert anon.get("/api/admin/products").status_code == 200


def test_manager_supplier_listing_and_product_options(
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Products | Sort/clear suppliers & reject bad IDs | Prevents broken supplier links"""
    for name in ("  Zebra Roasters  ", "alpha beans", "Middle Farm"):
        resp = admin_client.post("/api/admin/suppliers", json={"name": name})
        assert resp.status_code == 201

    assert admin_client.post("/api/admin/suppliers", json={"name": "   "}).status_code == 422

    suppliers = admin_client.get("/api/admin/suppliers").json()
    assert [s["name"] for s in suppliers] == ["alpha beans", "Middle Farm", "Zebra Roasters"]

    first = make_product(name="Older Product", supplier_id=suppliers[0]["id"], is_published=True)
    second = make_product(name="Newer Draft", supplier_id=None, is_published=False)

    # Admin list returns both published and draft items ordered newest-first.
    admin_ids = [p["id"] for p in admin_client.get("/api/admin/products").json()]
    assert admin_ids == [second["id"], first["id"]]

    # Clearing supplier_id to None succeeds.
    cleared = admin_client.put(
        f"/api/admin/products/{first['id']}",
        json={**DEFAULT_PRODUCT_PAYLOAD, "name": first["name"], "supplier_id": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["supplier_id"] is None
    assert cleared.json()["supplier"] is None

    # Referencing an unknown supplier or non-existent product returns clear 4xx errors.
    bad_supplier = admin_client.post(
        "/api/admin/products",
        json={**DEFAULT_PRODUCT_PAYLOAD, "supplier_id": 999999},
    )
    assert bad_supplier.status_code == 400
    assert admin_client.put("/api/admin/products/999999", json=DEFAULT_PRODUCT_PAYLOAD).status_code == 404
    assert admin_client.patch("/api/admin/products/999999/publish").status_code == 404


def test_manager_can_unpublish_and_republish_product(
    client: TestClient,
    admin_client: TestClient,
    make_product,
) -> None:
    """Manager | Products | Hide item offline & bring back live | Lets staff pause & restore stock"""
    product = make_product(name="Seasonal Blend", is_published=True)

    hide = admin_client.patch(f"/api/admin/products/{product['id']}/publish")
    assert hide.status_code == 200 and hide.json()["is_published"] is False
    assert client.get(f"/api/products/{product['id']}").status_code == 404

    restore = admin_client.patch(f"/api/admin/products/{product['id']}/publish")
    assert restore.status_code == 200 and restore.json()["is_published"] is True
    assert client.get(f"/api/products/{product['id']}").status_code == 200


@pytest.mark.parametrize(
    "bad_override",
    [
        {"name": "   "},
        {"price_cents": -1},
        {"price_cents": 2_147_483_648},
        {"cost_cents": -5},
        {"category": "snacks"},
        {"photo_url": "ftp://example.com/coffee.jpg"},
    ],
    ids=[
        "empty name",
        "negative price",
        "price overflow",
        "negative cost",
        "invalid category",
        "non-HTTP photo URL",
    ],
)
def test_manager_rejects_invalid_product_inputs(
    admin_client: TestClient,
    bad_override: dict,
) -> None:
    """Manager | Validation | Rejects bad input | Stops broken data from being saved"""
    resp = admin_client.post(
        "/api/admin/products",
        json={**DEFAULT_PRODUCT_PAYLOAD, **bad_override},
    )
    assert resp.status_code == 422
