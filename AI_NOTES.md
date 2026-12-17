# AI Notes

## Tools & Division of Work

- **Tools:** Antigravity with Google **Gemini** models (a frontier Gemini model for architecture, implementation, refactors, and tests; a lighter Gemini model for smaller edits).
- **Division:** I owned product priorities, architectural boundaries, repo rules (`AGENTS.md`), and verification bars; Antigravity drafted plans, code, refactors, and tests under my review.
- **Pre-made Setup & DevEx:** The base environment setup and developer experience tooling (Docker/Compose scaffolding, debug/test overrides, `start.sh` / `test.sh` scripts, local devcontainer & VS Code formatting/debugging config, and agent setup/plugins) were pre-made beforehand so development time focused on Corner Roast's domain logic, architecture, and verification.

## Consequential Decision: Caching, the 5-Second Removal SLA & Multi-Replica Scaling

### 1. The Decision
How to serve **1,000 req/s bursts** and survive a Postgres outage while hiding recalled/sold-out items within **5 seconds**—staying with a single-process RAM cache (`Cache-Control: public, max-age=5`) vs. adding Redis or TTL caching for multiple replicas.

### 2. What the Tool Suggested
After building `CatalogCache` (`backend/cache.py`), the tool noted it blocks multi-replica scaling. I challenged that:

> *"also you said somthing about there is no option for replicas becuese of the chach? why is that?"*
> *"arnt the cache can be just 5 sec old?"*

It explained that a 5s server TTL plus `max-age=5` **stacks** staleness (`5s + 5s = 10s`), breaching the 5s SLA, and proposed shared Redis invalidation or a 2s background version-poll with `max-age=2` (`<= 4s`), plus a cache-mutating "Emergency Mode."

### 3. How I Evaluated It
I weighed the trade-offs against Corner Roast's scale (~150 products, ~50 edits/day, one-command startup):
- Pre-serialized RAM bytes already exceed 1,000 req/s by >3x, so Redis or cache-only "Soft Save" mutations add operational overhead and split-brain risk without solving a current bottleneck.
- When live SSE updates (`GET /api/products/events`) made `CatalogCache` feel heavy, I prototyped **direct Redis + Pub/Sub**. It worked, but added a 3rd container, test-key isolation, and a Redis hop per read (dropping burst capacity from ~3,245 to ~2,293 req/s; `p99` 18.8ms → 46.2ms). I reverted Redis and simplified `CatalogCache` to O(1) per-loop SSE wakeups with serialized writes.
- Checking `max-age <= 5` in a quiet API test doesn't prove SLAs hold under campaign load.

### 4. What I Accepted, Changed, or Rejected — and Why
- **Accepted** a Redis-free v1 (`CatalogCache` + SSE version push + `max-age=5`), documenting both multi-replica paths in `DESIGN.md`.
- **Accepted** scoped **Emergency Mode** (cached admin fallback + Cancel vs. Stop Shop offline toggle via SSE) and permanent delete; **rejected** Redis and cache-only "Soft Save" mutations in v1.
- **Changed** the test bar to time removals (<5s) and additions (<60s) live under 1,000+ req/s stress.

### 5. How I Verified the Result
Ran `./test.sh` (**33/33 passing**) against the live 2-container stack:
- **Zero-DB reads & Emergency Mode:** `0` SQL queries on public reads/SSE; storefront stayed `200 OK` on DB drop; admin reads fell back to cache; Stop Shop served `503 SITE_OFFLINE` + SSE status until restored.
- **Burst & SLAs:** `10,000` live calls over `9.32s` (**3,050+ req/s** avg, `0` errors); under `~3,000 req/s`, unpublish hid in **~200ms** (`<5s`), new item went live in **~252ms** (`<60s`), and SSE pushed updates in **~11ms**.
