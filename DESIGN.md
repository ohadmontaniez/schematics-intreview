# Corner Roast — Design Notes

## 1. Architecture

```mermaid
flowchart LR
    Shopper["Shopper (Anonymous)"] -->|"GET / & /api/products* + SSE /events"| App["FastAPI + React SPA (app)"]
    Manager["Manager (/admin)"] -->|"Session Cookie + CRUD / Emergency"| App

    subgraph AppProcess["Single Container (uvicorn)"]
        App -->|"Public reads & SSE: 0 DB queries, max-age=5"| Cache["In-Memory CatalogCache (versioned JSON + O(1) SSE)"]
        App -->|"Admin reads & writes"| Repo["CatalogRepository (SQLModel / SQLAlchemy)"]
        Repo -.->|"Startup & serialized writes: refresh() + notify"| Cache
    end

    Repo <-->|"TCP 5432"| DB[("PostgreSQL 16 (db): products + suppliers")]
```

Two Docker Compose services run the system: PostgreSQL 16 (`db`) and one container (`app`) serving `/api/*` and the prebuilt React/TS SPA (`dist/`). Startup (`lifespan`) creates tables, seeds 150 products if empty, and warms `CatalogCache`. `StoreService` (`backend/service.py`) delegates all PostgreSQL and cache operations to `CatalogRepository` (`backend/repository.py`).

## 2. Key Decisions & Trade-Offs

- **Lock-free RAM snapshot + SSE version push + `max-age=5` (`cache.py`, `service.py`, `Storefront.tsx`):** 150 published products serialize to ~60 KB of UTF-8 JSON. Serving pre-encoded bytes eliminates Postgres and serialization from the hot path, clears 1,000 req/s bursts, survives DB outages, and bounds HTTP staleness to `<= 5s`. Refreshes are serialized under `_write_lock` (preventing out-of-order swaps); public changes bump `version` (draft writes are ignored) and wake open tabs via O(1) per-loop SSE (`GET /api/products/events`), triggering a silent `/api/products?v=N` fetch without reload (closing an open detail modal with a notice if its item was removed). *Turned down:* per-request Postgres queries, constant client polling, and Redis in v1.
- **Direct Postgres admin CRUD + Emergency Mode (`repository.py`, `service.py`, `Admin.tsx`):** Managers see drafts, internal fields, and immediate read-your-own-writes across create, edit, publish/unpublish, and permanent delete (`DELETE /api/admin/products/{id}`). During a DB outage, shoppers stay `200 OK` on RAM cache, admin reads fall back to cached catalog (`X-Emergency-Cached: 1`), and failed writes return `503 DB_UNAVAILABLE` prompting **Cancel (Keep Shop Running)** or **Stop Shop (Site Offline)** (`POST /api/admin/emergency/terminate` serves `503 SITE_OFFLINE` + `Cache-Control: no-store` and pushes an SSE `status` event until restored via `/restore`). *Turned down in v1:* cache-only "Soft Save" mutations to avoid DB/cache split-brain.
- **Strict DTO boundary on shared `SQLModel` bases (`common/`, `models/`, `models/dtos/`):** `ProductSimpleDto` physically omits `cost_cents`, `supplier`, `supplier_id`, `private_note`, and `is_published`. Shared `ProductBase`/`SupplierBase` avoid field duplication; `BaseDto` enforces `extra="forbid"` + trimming (overridden for passwords); explicit `sa_type=String` + `CheckConstraint` avoids Postgres `ENUM` drift. Normalized `suppliers` + inline combobox prevent supplier spelling drift.
- **Two-service Compose, plain React/TS SPA, integer cents, server-backed sessions:** One-command startup (`./start.sh`), exact cent arithmetic, and random `HttpOnly` session tokens (`secrets.token_urlsafe(32)`, 8h TTL, `hmac.compare_digest`, logout revocation) sized for the single-manager brief.

## 3. How It Serves Corner Roast — and Where It Struggles

**Fit:** **1,000 req/s bursts** hit RAM with 0 DB queries (>3,000 req/s measured); **~50 edits/day** rebuild synchronously in milliseconds; **< 1m adds & < 5s removals** propagate via SSE in ~10ms and expire from HTTP caches in `<= 5s`; **storefront uptime** survives DB drops with an admin Emergency Stop switch.

### Verification Summary (`./test.sh` — 34/34 passing)

| Scope | Subject | Tests | Verified Behavior / Live Metrics |
|---|---|---:|---|
| Client | Browsing & Privacy | 4 | Live-only catalog, filters, 404 drafts, empty/bad filters; API & `ProductSimpleDto` leak zero private fields |
| Manager | Auth | 3 | 401 gating, case-insensitive email / exact password, forged/revoked/expired token rejection |
| Manager | Products & Validation | 10 | Create/edit/publish/unpublish/delete, supplier dedupe/sort/clear, 6 invalid-input `422` guards |
| Manager | Emergency Mode | 3 | Outage writes `503 DB_UNAVAILABLE`, cached admin read fallback, admin-only terminate & restore |
| System | Startup, Models & Emergency | 4 | Idempotent 150-item seed, Postgres schema/DTO contracts, Stop Shop `503 SITE_OFFLINE` + SSE status push |
| System | Cache & Resilience | 5 | 0 DB queries on reads & SSE, concurrent read/write safety, DB-outage survival, SSE push, `max-age <= 5` |
| System | Stress (Live) | 5 | 10k calls/10s (>3k req/s avg); under ~3k req/s: hide ~200ms (<5s), add ~250ms (<60s); live SSE push ~11ms |

**Where it would struggle:**
- **Multiple replicas & sessions:** In-process `CatalogCache`, SSE subscribers, and `AdminSessionStore` live in one container; sibling replicas would stay stale and wouldn't share sessions or offline state.
- **SSE thundering herd:** Pushing `{"version": N}` causes all open tabs to fetch `/api/products?v=N` at once. Fine at 150 SKUs (~60 KB from RAM) and ~50 edits/day, and `?v=N` is CDN-cacheable so a CDN collapses the burst—without a CDN, very high open-tab counts would spike origin egress.
- **Cold start during DB outage:** Cache survives mid-run DB drops, but restarting `app` while Postgres is down fails `lifespan`.
- **Catalog growth (> 10k SKUs) & external photos:** Full-catalog rebuilds/responses need pagination; hotlinked Unsplash URLs rely on third-party uptime.

## 4. Left Out & Next With More Time

- **Left out:** Cart, checkout, payments, shopper accounts, search/pagination, image upload, Alembic migrations, and Emergency Mode **"Soft Save"** (queued cache-only edits reconciled after DB recovery).
- **Next with more time:** Live container-stop DB-down chaos test (currently simulated at the SQLAlchemy session layer), Emergency Mode Soft Save with reconciliation, Alembic migrations, and search/pagination.

## 5. Production Readiness

- **Multi-replica cache, SSE & sessions:** Move `CatalogCache`, SSE fan-out, Emergency offline state, and `AdminSessionStore` to **shared Redis** (cache + Pub/Sub), or use per-replica 2s background version-polling + `max-age=2` (`<= 4s` stacked staleness). Front `/api/products?v=N` with a CDN (or add client jitter / SSE deltas) to absorb SSE thundering herds.
- **Auth & security:** Argon2/bcrypt password hashes, `Secure` + `HttpOnly` + `SameSite` cookies over HTTPS, CSRF protection, and login rate limiting.
- **DB ops & observability:** Alembic migrations (remove startup `create_all`), automated backups, connection pooling, `/healthz` + `/readyz` probes, object-storage images behind CDN, structured logs, and latency/5xx/cache-staleness alerts.
