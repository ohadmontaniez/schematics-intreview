# Corner Roast

Online storefront and catalog manager for **Corner Roast** (coffee beans, brewing gear, and gift boxes), built with FastAPI, SQLModel, PostgreSQL 16, and React + TypeScript.

## Quick Start (One Command)

**Prerequisite:** Docker with Compose (`docker compose`).

```bash
./start.sh
```

`./start.sh` automatically creates `.env` from `.env.example` if missing, builds the React SPA and FastAPI container, starts PostgreSQL 16, seeds the initial catalog on first run, and serves the app at `http://localhost:8000`.

- Stop services: `docker compose down`
- Reset database & re-seed: `docker compose down -v && ./start.sh`

## URLs & Manager Login

- **Storefront (anonymous shoppers):** http://localhost:8000
- **Manager Dashboard:** http://localhost:8000/admin
- **Manager Credentials:** `admin@cornerroast.com` / `admin123` (configured via `.env`)

## Seed Data

On first startup, the backend idempotently seeds **150 products** across normalized suppliers:
- 50 `beans` (44 published, 6 drafts)
- 50 `gear` (43 published, 7 drafts)
- 50 `gifts` (43 published, 7 drafts)

Total: **130 published** on the storefront, **20 unpublished** visible only to managers.

## Tests

Runs all **34 automated tests** (`Client`, `Manager`, and `System`) against PostgreSQL (rolled back per test so dev data stays intact), including Emergency Mode outage checks and live 1,000 req/s burst & SLA verification:

```bash
./test.sh          # Full suite (all 34 tests, ~15s)
./test.sh fast     # API, DTO, Emergency Mode, and resilience tests only (skips 10s stress test)
./test.sh stress   # Live 1,000 req/s burst, SLA, and live SSE tests only
```

## Assumptions & Scope Notes

- **Single manager account & session auth:** Per the brief (one seeded manager account; registration, password reset, and roles out of scope), login validates env-configured credentials with constant-time comparison and issues random server-backed `HttpOnly` session tokens (8h TTL, revoked on logout). Production hardening is detailed in [DESIGN.md](DESIGN.md).
- **Currency & photos:** Prices and internal costs are stored as integer US cents (`USD`); photos are external HTTP(S) URLs (no image upload/storage).
- **Publish toggle, hard delete & Emergency Mode:** Managers can unpublish items temporarily or permanently delete them (`DELETE /api/admin/products/{id}`). If PostgreSQL drops, shoppers keep browsing from RAM cache, admin views fall back to cached data, and failed writes offer **Cancel (Keep Shop Running)** or **Stop Shop (Site Offline)** with instant SSE notification until restored.
- **Time spent:** ~5 hours.

## Further Reading

- Architecture, trade-offs, limits, and production readiness: [DESIGN.md](DESIGN.md)
- AI workflow & decision walkthrough: [AI_NOTES.md](AI_NOTES.md)
