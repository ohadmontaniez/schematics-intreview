import os
import socket
import sys
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import Connection, delete
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


def _configure_database_url() -> None:
    """Resolve DATABASE_URL before importing backend modules.

    Uses TEST_DATABASE_URL if explicitly provided; otherwise reuses the project's
    existing DATABASE_URL (falling back from Docker's `db` hostname to `localhost`
    when pytest runs outside the Compose network).
    """
    repo_root = Path(__file__).resolve().parents[2]
    load_dotenv(repo_root / ".env")

    raw_url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not raw_url:
        return

    url = make_url(raw_url)
    if url.host == "db":
        try:
            socket.getaddrinfo("db", url.port or 5432)
        except socket.gaierror:
            url = url.set(host="localhost")
            raw_url = url.render_as_string(hide_password=False)

    os.environ["DATABASE_URL"] = raw_url


_configure_database_url()

import cache
import config
import db
import main
from models import Product, Supplier

PUBLIC_REQUIRED_FIELDS = frozenset(
    {"id", "name", "description", "category", "price_cents", "photo_url"}
)
INTERNAL_FORBIDDEN_FIELDS = frozenset(
    {"cost_cents", "supplier", "supplier_id", "private_note"}
)

DEFAULT_PRODUCT_PAYLOAD: dict[str, Any] = {
    "name": "Test Ethiopia Pour-Over",
    "description": "Bright jasmine and bergamot filter roast.",
    "category": "beans",
    "price_cents": 1950,
    "photo_url": "https://example.com/coffee.jpg",
    "is_published": True,
    "cost_cents": 900,
    "supplier_id": None,
    "private_note": "Internal test cupping note.",
}


_TEST_LABELS: dict[str, tuple[str, str, str, str]] = {}
_TEST_RESULTS: list[tuple[str, str, str, str, str, str, float]] = []
_TOTAL_TESTS = 0
_COMPLETED_TESTS = 0


def _write_progress(text: str, final: bool = False) -> None:
    stream = sys.__stderr__
    if stream is None:
        return
    if stream.isatty():
        stream.write(f"\r\033[2K{text}" + ("\n" if final else ""))
    else:
        stream.write(f"{text}\n")
    stream.flush()


def pytest_configure(config: pytest.Config) -> None:
    config._extra_summary_lines = []  # type: ignore[attr-defined]
    config._test_metric_times = {}  # type: ignore[attr-defined]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    global _TOTAL_TESTS
    _TOTAL_TESTS = len(items)
    for item in items:
        doc = (getattr(item, "obj", None).__doc__ or "").strip()
        first_line = doc.splitlines()[0].rstrip(".") if doc else item.name
        parts = [part.strip() for part in first_line.split("|")]
        if len(parts) >= 4:
            scope, title, label, why = parts[0], parts[1], parts[2], parts[3]
        elif len(parts) == 3:
            scope, title, label, why = parts[0], parts[1], parts[2], ""
        elif len(parts) == 2:
            scope, title, label, why = "System", parts[0], parts[1], ""
        else:
            scope, title, label, why = "System", "General", first_line, ""
        callspec = getattr(item, "callspec", None)
        if callspec is not None and callspec.id:
            label = f"{label} ({callspec.id})"
        _TEST_LABELS[item.nodeid] = (scope, title, label, why)


def pytest_runtest_logstart(nodeid: str) -> None:
    if _TOTAL_TESTS <= 0:
        return
    _, title, _, _ = _TEST_LABELS.get(nodeid, ("System", "General", nodeid, ""))
    current = min(_COMPLETED_TESTS + 1, _TOTAL_TESTS)
    filled = int(20 * _COMPLETED_TESTS / _TOTAL_TESTS)
    bar = "#" * filled + "." * (20 - filled)
    if sys.__stderr__ is not None and sys.__stderr__.isatty():
        _write_progress(f"Running [{bar}] {current:>{len(str(_TOTAL_TESTS))}}/{_TOTAL_TESTS}  {title}...")


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    global _COMPLETED_TESTS
    if report.when == "call" or (report.when == "setup" and report.failed):
        _COMPLETED_TESTS += 1
        scope, title, label, why = _TEST_LABELS.get(
            report.nodeid, ("System", "General", report.nodeid, "")
        )
        outcome = "PASS" if report.passed else ("SKIP" if report.skipped else "FAIL")
        _TEST_RESULTS.append((report.nodeid, scope, title, label, why, outcome, report.duration))
        if _TOTAL_TESTS > 0 and sys.__stderr__ is not None and sys.__stderr__.isatty():
            filled = int(20 * _COMPLETED_TESTS / _TOTAL_TESTS)
            bar = "#" * filled + "." * (20 - filled)
            _write_progress(
                f"Running [{bar}] {_COMPLETED_TESTS:>{len(str(_TOTAL_TESTS))}}/{_TOTAL_TESTS}  {title}",
                final=(_COMPLETED_TESTS == _TOTAL_TESTS),
            )


def pytest_terminal_summary(terminalreporter: Any, config: pytest.Config) -> None:
    if not _TEST_RESULTS:
        return

    metric_times: dict[str, str] = getattr(config, "_test_metric_times", {})

    # Group by scope, then by title (preserving first-seen title order within each scope).
    grouped: dict[str, dict[str, list[tuple[str, str, str, str]]]] = {}
    for nodeid, scope, title, label, why, outcome, duration in _TEST_RESULTS:
        time_display = metric_times.get(nodeid) or (
            f"{duration * 1000:.1f}ms" if duration < 1.0 else f"{duration:.2f}s"
        )
        grouped.setdefault(scope, {}).setdefault(title, []).append(
            (label, why, outcome, time_display)
        )

    ordered_scopes: list[str] = [s for s in ("Client", "Manager", "System") if s in grouped]
    ordered_scopes.extend(s for s in grouped if s not in ordered_scopes)

    all_rows = [
        (title, label, why, outcome, time_display)
        for titles in grouped.values()
        for title, items in titles.items()
        for label, why, outcome, time_display in items
    ]
    max_scope_count = max(
        sum(len(items) for items in titles.values()) for titles in grouped.values()
    )
    num_w = max(2, len(str(max_scope_count)))
    title_w = max(len("Title"), *(len(title) for title, _, _, _, _ in all_rows))
    name_w = max(len("Test Case"), *(len(label) for _, label, _, _, _ in all_rows))
    why_w = max(len("Why It's Needed"), *(len(why) for _, _, why, _, _ in all_rows))
    res_w = len("Result")
    time_w = max(len("Call / Avg"), *(len(t) for _, _, _, _, t in all_rows))

    border = (
        f"+-{'-' * num_w}-+-{'-' * title_w}-+-{'-' * name_w}-+"
        f"-{'-' * why_w}-+-{'-' * res_w}-+-{'-' * time_w}-+"
    )

    for scope in ordered_scopes:
        titles = grouped[scope]
        total_in_scope = sum(len(items) for items in titles.values())
        terminalreporter.write_line("")
        terminalreporter.write_line(f"=== {scope} ({total_in_scope}) ===", bold=True)
        terminalreporter.write_line(border)
        terminalreporter.write_line(
            f"| {'#':>{num_w}} | {'Title':<{title_w}} | {'Test Case':<{name_w}} "
            f"| {'Why It\'s Needed':<{why_w}} | {'Result':<{res_w}} | {'Call / Avg':>{time_w}} |"
        )
        terminalreporter.write_line(border)

        idx = 0
        for title, items in titles.items():
            for row_i, (label, why, outcome, time_display) in enumerate(items):
                idx += 1
                title_cell = title if row_i == 0 else ""
                terminalreporter.write(
                    f"| {idx:>{num_w}} | {title_cell:<{title_w}} | {label:<{name_w}} "
                    f"| {why:<{why_w}} | "
                )
                color = {"green": True} if outcome == "PASS" else ({"yellow": True} if outcome == "SKIP" else {"red": True})
                terminalreporter.write(f"{outcome:<{res_w}}", bold=True, **color)
                terminalreporter.write_line(f" | {time_display:>{time_w}} |")
            terminalreporter.write_line(border)

    extra_lines = getattr(config, "_extra_summary_lines", [])
    if extra_lines:
        terminalreporter.write_line("")
        for line in extra_lines:
            terminalreporter.write_line(line)


@pytest.fixture(scope="session", autouse=True)
def init_schema() -> Generator[None, None, None]:
    db.init_db()
    try:
        yield
    finally:
        db.engine.dispose()


@pytest.fixture(autouse=True)
def isolated_db(request: pytest.FixtureRequest) -> Generator[Connection | None, None, None]:
    """Run each API test inside a rolled-back Postgres transaction via savepoints.

    Skipped for `@pytest.mark.system` tests so live full-stack HTTP stress tests
    never hold uncommitted row locks against the running server's Postgres tables.
    """
    if request.node.get_closest_marker("system") is not None:
        yield None
        return

    connection = db.engine.connect()
    outer_tx = connection.begin()

    setup_session = Session(
        bind=connection,
        autoflush=False,
        autocommit=False,
        join_transaction_mode="create_savepoint",
    )
    setup_session.execute(delete(Product))
    setup_session.execute(delete(Supplier))
    setup_session.commit()
    main.store_service.repository.reset_emergency_state()
    cache.catalog_cache.refresh(setup_session)
    setup_session.close()

    def _override_get_db() -> Generator[Session, None, None]:
        req_session = Session(
            bind=connection,
            autoflush=False,
            autocommit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield req_session
        finally:
            req_session.close()

    main.app.dependency_overrides[db.get_db] = _override_get_db
    try:
        yield connection
    finally:
        main.store_service.repository.reset_emergency_state()
        main.app.dependency_overrides.pop(db.get_db, None)
        outer_tx.rollback()
        connection.close()


@pytest.fixture()
def client() -> TestClient:
    """Anonymous shopper client (no lifespan trigger so dev DB is untouched)."""
    return TestClient(main.app)


@pytest.fixture()
def admin_client() -> TestClient:
    """Authenticated manager client via the public login contract."""
    test_client = TestClient(main.app)
    resp = test_client.post(
        "/api/admin/login",
        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
    )
    assert resp.status_code == 200, f"Admin login failed: {resp.text}"
    return test_client


@pytest.fixture()
def make_product(admin_client: TestClient) -> Callable[..., dict[str, Any]]:
    """Centralized product factory so future DTO additions only update one place."""

    def _create(**overrides: Any) -> dict[str, Any]:
        payload = {**DEFAULT_PRODUCT_PAYLOAD, **overrides}
        resp = admin_client.post("/api/admin/products", json=payload)
        assert resp.status_code == 201, f"Failed to create product: {resp.text}"
        return resp.json()

    return _create
