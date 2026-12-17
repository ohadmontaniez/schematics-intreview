import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest

import config
from tests.conftest import DEFAULT_PRODUCT_PAYLOAD

pytestmark = pytest.mark.system

_BACKEND_DIST_INDEX = Path(__file__).resolve().parents[1] / "dist" / "index.html"


def _is_reachable(base_url: str) -> bool:
    try:
        resp = httpx.get(f"{base_url}/api/products", timeout=1.5)
        return resp.status_code == 200
    except httpx.HTTPError:
        return False


def _discover_live_urls() -> list[str]:
    """Build candidate URLs, expanding all Docker DNS IPs for `app` to avoid self-collision."""
    explicit = os.getenv("SYSTEM_URL")
    if explicit:
        return [explicit.rstrip("/")]

    candidates: list[str] = []
    try:
        infos = socket.getaddrinfo("app", 8000, type=socket.SOCK_STREAM)
        for _, _, _, _, sockaddr in infos:
            ip = sockaddr[0]
            url = f"http://{ip}:8000"
            if url not in candidates:
                candidates.append(url)
    except socket.gaierror:
        pass

    candidates.append("http://localhost:8000")
    return candidates


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def system_target() -> Generator[tuple[str, bool], None, None]:
    """Return `(base_url, expect_spa)` targeting the live server or a local uvicorn fallback."""
    for url in _discover_live_urls():
        if _is_reachable(url):
            yield url, True
            return

    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if _is_reachable(url):
                break
            time.sleep(0.2)
        else:
            raise RuntimeError(f"Failed to start live uvicorn server at {url}")
        yield url, _BACKEND_DIST_INDEX.is_file()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


async def _send_on_connection(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    raw_requests: list[bytes],
    worker_id: int,
    count: int,
    latencies_ms: list[float],
    statuses: list[int],
) -> None:
    for i in range(count):
        req_bytes = raw_requests[(worker_id + i) % len(raw_requests)]
        t0 = time.perf_counter()
        writer.write(req_bytes)
        await writer.drain()

        status_line = await reader.readline()
        if not status_line:
            statuses.append(0)
            continue
        status_code = int(status_line.split(b" ", 2)[1])

        content_length = 0
        while True:
            header = await reader.readline()
            if header in (b"\r\n", b"\n", b""):
                break
            if header.lower().startswith(b"content-length:"):
                content_length = int(header.split(b":", 1)[1].strip())

        if content_length > 0:
            await reader.readexactly(content_length)

        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        statuses.append(status_code)


async def _run_http_burst(
    base_url: str,
    paths: list[str],
    total_requests: int,
    concurrency: int = 50,
) -> tuple[float, list[float], list[int]]:
    """Send real HTTP/1.1 keep-alive GET requests over concurrent TCP connections."""
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    raw_requests = [
        f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: keep-alive\r\n\r\n".encode()
        for path in paths
    ]

    per_worker = total_requests // concurrency
    remainder = total_requests % concurrency
    latencies_ms: list[float] = []
    statuses: list[int] = []

    async def _worker(worker_id: int, count: int) -> None:
        reader, writer = await asyncio.open_connection(host, port)
        try:
            await _send_on_connection(
                reader, writer, raw_requests, worker_id, count, latencies_ms, statuses
            )
        finally:
            writer.close()
            await writer.wait_closed()

    start = time.perf_counter()
    await asyncio.gather(
        *(_worker(i, per_worker + (1 if i < remainder else 0)) for i in range(concurrency))
    )
    elapsed = time.perf_counter() - start
    return elapsed, latencies_ms, statuses


async def _run_sustained_load(
    base_url: str,
    paths: list[str],
    rps_target: int = 1000,
    duration_seconds: int = 10,
    concurrency: int = 50,
) -> tuple[float, list[float], list[float], list[int]]:
    """Sustain `rps_target` requests every second for `duration_seconds` over persistent TCP connections."""
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    raw_requests = [
        f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: keep-alive\r\n\r\n".encode()
        for path in paths
    ]

    per_worker = rps_target // concurrency
    remainder = rps_target % concurrency
    connections = [await asyncio.open_connection(host, port) for _ in range(concurrency)]

    wave_durations: list[float] = []
    latencies_ms: list[float] = []
    statuses: list[int] = []

    overall_start = time.perf_counter()
    try:
        for sec in range(duration_seconds):
            wave_start = time.perf_counter()
            await asyncio.gather(
                *(
                    _send_on_connection(
                        reader,
                        writer,
                        raw_requests,
                        worker_id + sec,
                        per_worker + (1 if worker_id < remainder else 0),
                        latencies_ms,
                        statuses,
                    )
                    for worker_id, (reader, writer) in enumerate(connections)
                )
            )
            wave_elapsed = time.perf_counter() - wave_start
            wave_durations.append(wave_elapsed)

            # Live wave-by-wave loading indicator on stderr.
            stream = sys.__stderr__
            if stream is not None:
                done = sec + 1
                bar = "#" * done + "." * (duration_seconds - done)
                wave_rps = rps_target / max(wave_elapsed, 1e-6)
                msg = (
                    f"  Stress 10s [{bar}] {done:>2}/{duration_seconds}s | "
                    f"{done * rps_target:>6,}/{duration_seconds * rps_target:,} calls "
                    f"({wave_rps:,.0f} req/s)"
                )
                if stream.isatty():
                    stream.write(f"\r\033[2K{msg}" + ("\n" if done == duration_seconds else ""))
                else:
                    stream.write(f"{msg}\n")
                stream.flush()

            # Pace to 1-second windows (except after the final wave) so the run spans 10 full seconds.
            if sec < duration_seconds - 1:
                remaining = 1.0 - wave_elapsed
                if remaining > 0:
                    await asyncio.sleep(remaining)
    finally:
        for _, writer in connections:
            writer.close()
        await asyncio.gather(*(writer.wait_closed() for _, writer in connections), return_exceptions=True)

    total_elapsed = time.perf_counter() - overall_start
    return total_elapsed, wave_durations, latencies_ms, statuses


def test_system_handles_1000_requests_per_second_for_10_seconds(
    system_target: tuple[str, bool],
    request: pytest.FixtureRequest,
) -> None:
    """System | Stress | Handles 1,000 req/s for 10s | Proves shop survives traffic spikes"""
    system_url, _ = system_target
    products = httpx.get(f"{system_url}/api/products", timeout=5.0).json()
    assert products, "Live system must have seeded published products before stress testing"
    sample_id = products[0]["id"]

    paths = [
        "/api/products",
        "/api/products?category=beans",
        "/api/products?category=gear",
        "/api/products?category=gifts",
        f"/api/products/{sample_id}",
    ]

    # Brief warmup before the 10-second sustained run.
    asyncio.run(_run_http_burst(system_url, paths, total_requests=100, concurrency=20))

    rps_target = 1000
    duration_seconds = 10
    total_expected = rps_target * duration_seconds

    total_elapsed, wave_durations, latencies_ms, statuses = asyncio.run(
        _run_sustained_load(
            system_url,
            paths,
            rps_target=rps_target,
            duration_seconds=duration_seconds,
            concurrency=50,
        )
    )

    latencies_ms.sort()
    avg_ms = sum(latencies_ms) / len(latencies_ms)
    p50 = latencies_ms[len(latencies_ms) // 2]
    p95 = latencies_ms[int(len(latencies_ms) * 0.95)]
    p99 = latencies_ms[int(len(latencies_ms) * 0.99)]
    slowest_wave = max(wave_durations)
    min_capacity_rps = rps_target / slowest_wave
    avg_capacity_rps = rps_target / (sum(wave_durations) / len(wave_durations))

    request.config._test_metric_times[request.node.nodeid] = f"{avg_ms:.1f}ms avg"  # type: ignore[attr-defined]
    request.config._extra_summary_lines.append(  # type: ignore[attr-defined]
        f"Stress ({system_url}): {total_expected:,} calls over {total_elapsed:.2f}s "
        f"| 10/10 waves >= {rps_target:,} req/s "
        f"(avg capacity {avg_capacity_rps:,.0f} req/s, min {min_capacity_rps:,.0f} req/s) "
        f"| avg={avg_ms:.1f}ms p50={p50:.1f}ms p95={p95:.1f}ms p99={p99:.1f}ms"
    )

    assert len(statuses) == total_expected
    assert all(code == 200 for code in statuses), f"Non-200 responses seen: {set(statuses)}"
    assert slowest_wave <= 1.0, (
        f"A 1-second window missed the 1,000 req/s target "
        f"(slowest 1,000-call wave took {slowest_wave:.3f}s = {min_capacity_rps:.0f} req/s)"
    )


def test_system_mixed_shopper_burst_and_admin_access(
    system_target: tuple[str, bool],
    request: pytest.FixtureRequest,
) -> None:
    """System | Stress | Admin works during shopper burst | Lets staff work during peak traffic"""
    system_url, expect_spa = system_target

    spa_resp = httpx.get(f"{system_url}/", timeout=5.0)
    if expect_spa:
        assert spa_resp.status_code == 200
        assert "text/html" in spa_resp.headers.get("content-type", "")
    else:
        assert spa_resp.status_code == 404

    with httpx.Client(base_url=system_url, timeout=5.0) as admin_http:
        login = admin_http.post(
            "/api/admin/login",
            json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
        )
        assert login.status_code == 200

        async def _mixed_workload() -> tuple[list[float], list[int], list[int]]:
            burst_task = asyncio.create_task(
                _run_http_burst(
                    system_url,
                    ["/api/products", "/api/products?category=beans", "/api/products?category=gear"],
                    total_requests=600,
                    concurrency=30,
                )
            )
            admin_codes: list[int] = []
            for _ in range(10):
                r_prod = await asyncio.to_thread(admin_http.get, "/api/admin/products")
                r_supp = await asyncio.to_thread(admin_http.get, "/api/admin/suppliers")
                admin_codes.extend([r_prod.status_code, r_supp.status_code])

            _, shopper_latencies_ms, shopper_codes = await burst_task
            return shopper_latencies_ms, shopper_codes, admin_codes

        shopper_latencies_ms, shopper_codes, admin_codes = asyncio.run(_mixed_workload())

    avg_ms = sum(shopper_latencies_ms) / len(shopper_latencies_ms)
    request.config._test_metric_times[request.node.nodeid] = f"{avg_ms:.1f}ms avg"  # type: ignore[attr-defined]
    assert len(shopper_codes) == 600
    assert all(code == 200 for code in shopper_codes)
    assert all(code == 200 for code in admin_codes)


async def _run_continuous_stress(
    base_url: str,
    paths: list[str],
    stop_event: threading.Event,
    ready_event: threading.Event,
    concurrency: int = 50,
) -> tuple[int, int, float]:
    """Hammer storefront endpoints over persistent TCP connections until `stop_event` is set."""
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    raw_requests = [
        f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: keep-alive\r\n\r\n".encode()
        for path in paths
    ]

    total = 0
    errors = 0
    connections = [await asyncio.open_connection(host, port) for _ in range(concurrency)]

    async def _worker(worker_id: int, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal total, errors
        idx = worker_id
        while not stop_event.is_set():
            req_bytes = raw_requests[idx % len(raw_requests)]
            idx += 1
            writer.write(req_bytes)
            await writer.drain()

            status_line = await reader.readline()
            if not status_line:
                errors += 1
                break
            status_code = int(status_line.split(b" ", 2)[1])
            content_length = 0
            while True:
                header = await reader.readline()
                if header in (b"\r\n", b"\n", b""):
                    break
                if header.lower().startswith(b"content-length:"):
                    content_length = int(header.split(b":", 1)[1].strip())
            if content_length > 0:
                await reader.readexactly(content_length)

            total += 1
            if status_code != 200:
                errors += 1
            if total >= concurrency * 2:
                ready_event.set()

    start = time.perf_counter()
    try:
        await asyncio.gather(
            *(_worker(i, reader, writer) for i, (reader, writer) in enumerate(connections))
        )
    finally:
        for _, writer in connections:
            writer.close()
        await asyncio.gather(*(writer.wait_closed() for _, writer in connections), return_exceptions=True)

    return total, errors, time.perf_counter() - start


def _cleanup_live_product(admin_http: httpx.Client, product_id: int) -> None:
    """Delete a temporary live stress-test product via the admin API (clears Postgres & cache)."""
    resp = admin_http.delete(f"/api/admin/products/{product_id}")
    assert resp.status_code in (204, 404), f"Cleanup failed for product {product_id}: {resp.text}"


def test_system_removal_under_stress_within_5_seconds(
    system_target: tuple[str, bool],
    request: pytest.FixtureRequest,
) -> None:
    """System | Stress | Hides item < 5s under 1,000 req/s | Keeps 5s removal SLA under heavy load"""
    system_url, _ = system_target
    stress_paths = ["/api/products", "/api/products?category=beans", "/api/products?category=gear"]

    with httpx.Client(base_url=system_url, timeout=5.0) as admin_http, httpx.Client(
        base_url=system_url, timeout=5.0
    ) as shopper_http:
        assert (
            admin_http.post(
                "/api/admin/login",
                json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
            ).status_code
            == 200
        )

        created = admin_http.post(
            "/api/admin/products",
            json={**DEFAULT_PRODUCT_PAYLOAD, "name": "Stress Removal SLA Roast", "is_published": True},
        )
        assert created.status_code == 201
        product_id = created.json()["id"]

        stop_event = threading.Event()
        ready_event = threading.Event()
        stress_result: dict[str, float | int] = {}

        def _bg_stress() -> None:
            total, errors, dur = asyncio.run(
                _run_continuous_stress(system_url, stress_paths, stop_event, ready_event, concurrency=50)
            )
            stress_result.update(total=total, errors=errors, dur=dur)

        stress_thread = threading.Thread(target=_bg_stress, daemon=True)
        try:
            assert shopper_http.get(f"/api/products/{product_id}").status_code == 200

            stress_thread.start()
            assert ready_event.wait(timeout=5.0), "Background stress traffic failed to start"

            # Unpublish under active load and stop as soon as removal propagates (no full 5s wait).
            t0 = time.perf_counter()
            unpub = admin_http.patch(f"/api/admin/products/{product_id}/publish")
            assert unpub.status_code == 200

            deadline = t0 + 5.0
            removed_in: float | None = None
            while time.perf_counter() < deadline:
                detail = shopper_http.get(f"/api/products/{product_id}")
                catalog = shopper_http.get("/api/products")
                if detail.status_code == 404 and all(p["id"] != product_id for p in catalog.json()):
                    removed_in = time.perf_counter() - t0
                    break
                time.sleep(0.01)

            stop_event.set()
            stress_thread.join(timeout=5.0)

            assert removed_in is not None, "Product was still visible after the 5-second removal SLA"
            assert removed_in < 5.0
            assert stress_result["errors"] == 0
            burst_rps = stress_result["total"] / max(stress_result["dur"], 1e-6)
            assert burst_rps >= 1000.0, f"Background stress only reached {burst_rps:.0f} req/s"

            request.config._test_metric_times[request.node.nodeid] = f"{removed_in * 1000:.1f}ms"  # type: ignore[attr-defined]
            request.config._extra_summary_lines.append(  # type: ignore[attr-defined]
                f"Stress 5s Removal SLA: hidden in {removed_in * 1000:.1f}ms (< 5,000ms) "
                f"during {stress_result['total']:,} concurrent calls ({burst_rps:,.0f} req/s)"
            )
        finally:
            stop_event.set()
            if stress_thread.is_alive():
                stress_thread.join(timeout=5.0)
            _cleanup_live_product(admin_http, product_id)


def test_system_new_item_under_stress_within_1_minute(
    system_target: tuple[str, bool],
    request: pytest.FixtureRequest,
) -> None:
    """System | Stress | Shows new item < 60s under load | Keeps 60s launch SLA under heavy load"""
    system_url, _ = system_target
    stress_paths = ["/api/products", "/api/products?category=beans", "/api/products?category=gifts"]

    with httpx.Client(base_url=system_url, timeout=5.0) as admin_http, httpx.Client(
        base_url=system_url, timeout=5.0
    ) as shopper_http:
        assert (
            admin_http.post(
                "/api/admin/login",
                json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
            ).status_code
            == 200
        )

        product_id: int | None = None
        stop_event = threading.Event()
        ready_event = threading.Event()
        stress_result: dict[str, float | int] = {}

        def _bg_stress() -> None:
            total, errors, dur = asyncio.run(
                _run_continuous_stress(system_url, stress_paths, stop_event, ready_event, concurrency=50)
            )
            stress_result.update(total=total, errors=errors, dur=dur)

        stress_thread = threading.Thread(target=_bg_stress, daemon=True)
        try:
            stress_thread.start()
            assert ready_event.wait(timeout=5.0), "Background stress traffic failed to start"

            # Add a new published product under active load and stop as soon as shoppers see it.
            t0 = time.perf_counter()
            created = admin_http.post(
                "/api/admin/products",
                json={
                    **DEFAULT_PRODUCT_PAYLOAD,
                    "name": "Stress New Arrival Roast",
                    "price_cents": 2390,
                    "is_published": True,
                },
            )
            assert created.status_code == 201
            product_id = created.json()["id"]

            deadline = t0 + 60.0
            visible_in: float | None = None
            while time.perf_counter() < deadline:
                detail = shopper_http.get(f"/api/products/{product_id}")
                catalog = shopper_http.get("/api/products")
                if (
                    detail.status_code == 200
                    and detail.json()["name"] == "Stress New Arrival Roast"
                    and any(p["id"] == product_id for p in catalog.json())
                ):
                    visible_in = time.perf_counter() - t0
                    break
                time.sleep(0.01)

            stop_event.set()
            stress_thread.join(timeout=5.0)

            assert visible_in is not None, "New product did not appear within the 60-second SLA"
            assert visible_in < 60.0
            assert stress_result["errors"] == 0
            burst_rps = stress_result["total"] / max(stress_result["dur"], 1e-6)
            assert burst_rps >= 1000.0, f"Background stress only reached {burst_rps:.0f} req/s"

            request.config._test_metric_times[request.node.nodeid] = f"{visible_in * 1000:.1f}ms"  # type: ignore[attr-defined]
            request.config._extra_summary_lines.append(  # type: ignore[attr-defined]
                f"Stress 1-Min Add SLA: live in {visible_in * 1000:.1f}ms (< 60,000ms) "
                f"during {stress_result['total']:,} concurrent calls ({burst_rps:,.0f} req/s)"
            )
        finally:
            stop_event.set()
            if stress_thread.is_alive():
                stress_thread.join(timeout=5.0)
            if product_id is not None:
                _cleanup_live_product(admin_http, product_id)


async def _next_sse_catalog_version(lines_iter, timeout: float = 5.0) -> int:
    """Read SSE lines until the next `event: catalog` data payload arrives."""

    async def _read_event() -> int:
        event_name: str | None = None
        async for line in lines_iter:
            if line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:") and event_name == "catalog":
                payload = json.loads(line.removeprefix("data:").strip())
                return int(payload["version"])
        raise RuntimeError("SSE stream closed before next catalog event")

    return await asyncio.wait_for(_read_event(), timeout=timeout)


def test_system_live_sse_updates_without_refresh(
    system_target: tuple[str, bool],
    request: pytest.FixtureRequest,
) -> None:
    """System | Stress | Live SSE updates add & remove items | Keeps open shopper pages synced live"""
    system_url, _ = system_target

    async def _run_sse_check() -> tuple[float, float]:
        created_ids: list[int] = []
        async with httpx.AsyncClient(base_url=system_url, timeout=10.0) as admin_http, httpx.AsyncClient(
            base_url=system_url, timeout=10.0
        ) as shopper_http:
            login = await admin_http.post(
                "/api/admin/login",
                json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
            )
            assert login.status_code == 200

            try:
                async with shopper_http.stream("GET", "/api/products/events") as sse_resp:
                    assert sse_resp.status_code == 200
                    assert "text/event-stream" in sse_resp.headers.get("content-type", "")
                    lines_iter = sse_resp.aiter_lines()
                    v0 = await _next_sse_catalog_version(lines_iter, timeout=5.0)

                    # Draft creation must not emit a public catalog SSE event.
                    draft_resp = await admin_http.post(
                        "/api/admin/products",
                        json={
                            **DEFAULT_PRODUCT_PAYLOAD,
                            "name": "Live SSE Hidden Draft",
                            "is_published": False,
                        },
                    )
                    assert draft_resp.status_code == 201
                    created_ids.append(draft_resp.json()["id"])

                    # Publish a new product and measure live SSE push latency.
                    t_add = time.perf_counter()
                    pub_resp = await admin_http.post(
                        "/api/admin/products",
                        json={
                            **DEFAULT_PRODUCT_PAYLOAD,
                            "name": "Live SSE New Arrival",
                            "is_published": True,
                        },
                    )
                    assert pub_resp.status_code == 201
                    pub_id = pub_resp.json()["id"]
                    created_ids.append(pub_id)

                    v1 = await _next_sse_catalog_version(lines_iter, timeout=5.0)
                    add_ms = (time.perf_counter() - t_add) * 1000.0
                    assert v1 > v0

                    catalog_after_add = await shopper_http.get(f"/api/products?v={v1}")
                    assert catalog_after_add.status_code == 200
                    assert any(p["id"] == pub_id for p in catalog_after_add.json())

                    # Unpublish the product and measure live SSE removal push latency.
                    t_rem = time.perf_counter()
                    unpub_resp = await admin_http.patch(f"/api/admin/products/{pub_id}/publish")
                    assert unpub_resp.status_code == 200

                    v2 = await _next_sse_catalog_version(lines_iter, timeout=5.0)
                    rem_ms = (time.perf_counter() - t_rem) * 1000.0
                    assert v2 > v1

                    catalog_after_rem = await shopper_http.get(f"/api/products?v={v2}")
                    assert catalog_after_rem.status_code == 200
                    assert all(p["id"] != pub_id for p in catalog_after_rem.json())
                    detail_after_rem = await shopper_http.get(f"/api/products/{pub_id}?v={v2}")
                    assert detail_after_rem.status_code == 404

                    return add_ms, rem_ms
            finally:
                with httpx.Client(base_url=system_url, timeout=5.0) as sync_admin:
                    sync_admin.post(
                        "/api/admin/login",
                        json={"email": config.ADMIN_EMAIL, "password": config.ADMIN_PASSWORD},
                    )
                    for pid in created_ids:
                        _cleanup_live_product(sync_admin, pid)

    add_ms, rem_ms = asyncio.run(_run_sse_check())
    request.config._test_metric_times[request.node.nodeid] = f"{max(add_ms, rem_ms):.1f}ms"  # type: ignore[attr-defined]
    request.config._extra_summary_lines.append(  # type: ignore[attr-defined]
        f"Live SSE Push: add notified in {add_ms:.1f}ms, remove notified in {rem_ms:.1f}ms"
    )
