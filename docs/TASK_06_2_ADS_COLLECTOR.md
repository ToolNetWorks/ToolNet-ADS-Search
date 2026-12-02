# TASK 06.2 — ADS Collector & Data Ingestion

Updated: 2026-12-02 (UTC+7)<br>
Status: **DONE OFFLINE** (within TASK 06.2 scope). TASK 06.1 is **DONE**, TASK 06.A is **DONE**, TASK 06.3 is **NEXT**, TASK 06 overall stays **IN PROGRESS**, and TASK 04 remains **IN PROGRESS**.

## 1. Collector Architecture

The ADS Collector lives inside `backend/app/services/collector/` and follows the Modular Monolith layer boundaries (`Services → Repositories → DB`, `Services → SearchService → GatewayClient`):

- `backend/app/services/collector/service.py` (`CollectorService`): orchestrates Mode A (`ingest_search_response`, `ingest_ads` — zero Gateway calls) and Mode B (`collect_query` — single-page Gateway search by default when permitted), concurrency semaphore (`collector_max_concurrent_jobs`), `collector_job_timeout`, and job failure/cancellation lifecycle.
- `backend/app/services/collector/ingestion.py` (`BatchIngestionCoordinator`): coordinates bounded batch ingestion inside a caller-owned `AsyncSession` transaction using repositories only (no direct SQL in service).
- `backend/app/services/collector/deduplication.py`: normalizes and validates `NormalizedAd` records, parses dates/impressions/countries/statuses (`None` remains `"unknown"`), classifies creative URLs without downloading media, normalizes product domains via `utils/url_safety.py` + `normalize_product_domain` (excluding social/tracking redirectors), and deduplicates ads/fanpages/creatives/domains/observations within the batch before database writes.
- `backend/app/services/collector/policy.py` (`SourcePolicyRegistry`, `SourceStoragePolicy`): fail-closed storage permission verifier distinguishing `"storable"`, `"temporary_cache_only"`, and `"denied"`, enforcing country/creative URL scope, and preparing TASK 06.4 retention metadata without assuming commercial resale or storage rights by default.
- `backend/app/services/collector/provenance.py`: builds SHA-256 query fingerprints (reusing `search.pagination.query_fingerprint`), job/batch idempotency keys, observation fingerprints, and separates `response_received_at` from `observed_at` and `source_updated_at`.
- `backend/app/services/collector/schemas.py` & `exceptions.py`: Pydantic contracts (`CollectionRequest`, `IngestSearchRequest`, `IngestAdsRequest`, `CollectionResult`, `BatchResult`, `IngestionCounts`, `SkippedRecord`) and typed `ToolNetError` subclasses (`CollectorDisabledError`, `DuplicateCollectorJobError`, `SourceStorageDeniedError`, `CollectorInputError`, `InvalidAdvertisementError`, `CollectorTimeoutError`).

Repository extensions (flush-only; caller owns commit/rollback):

- `CollectorJobRepository` & `IngestionBatchRepository` (`backend/app/repositories/ingestion.py`): atomic `claim_or_get()` via PostgreSQL `INSERT ... ON CONFLICT DO NOTHING RETURNING` and `finalize()` preserving `completed_at >= started_at`.
- `FanpageRepository`, `AdvertisementRepository`, `AdvertisementSourceRepository`, `CreativeRepository`, `DomainRepository`, `AdvertisementObservationRepository`: deterministic key-sorted bulk `INSERT ... ON CONFLICT DO UPDATE` / `DO NOTHING` and verified-only `link_verified_advertisements()`.

Configuration added to `Settings` (`backend/app/core/config.py`) and `.env.example` (collector does not auto-start on import or FastAPI startup):

- `COLLECTOR_ENABLED=false`
- `COLLECTOR_LIVE_REQUESTS_ENABLED=false`
- `COLLECTOR_BATCH_SIZE=100`
- `COLLECTOR_MAX_PAGES_PER_JOB=1`
- `COLLECTOR_MAX_CONCURRENT_JOBS=1`
- `COLLECTOR_JOB_TIMEOUT=180`

## 2. Transaction Flow & Budget Protection

1. **Pre-flight guards (no DB/HTTP)**: verify `collector_enabled=True`, validate `max_pages <= min(collector_max_pages_per_job, ads_max_requests_per_job)` (default 1 page), validate live request guardrails (`collector_live_requests_enabled` & `ads_live_requests_enabled`, allowing `httpx.MockTransport` for offline tests), validate search filters, and verify `SourcePolicyRegistry.require_storable()`.
2. **Transaction 1 — Atomic Job Claim**: insert `CollectorJob(status="running")` with `ON CONFLICT (idempotency_key) DO NOTHING` and commit immediately so no database transaction or row lock is ever held across upstream HTTP calls. Existing `running`/`queued`/`failed`/`cancelled` jobs raise `DuplicateCollectorJobError` (never auto-retrying unknown upstream state). Completed `succeeded`/`partial` jobs replay idempotently by default (`idempotent_replay=True`, 0 Gateway requests) or raise when `on_duplicate="raise"`.
3. **HTTP Phase (Mode B only, outside any DB transaction)**: execute at most 1 page via `SearchService.search` by default; no POST retry, no per-ad detail calls, no multi-provider fan-out, and no direct ToolzerHub/RapidAPI fallback.
4. **Transaction 2 — Atomic Batch Ingestion & Job Finalization**: claim `IngestionBatch` under `(collector_job_id, idempotency_key)` and execute bulk upserts in deterministic key order (`fanpages` → `advertisements` → `advertisement_sources` → `creatives` → `domains` → `advertisement_domains` for `verified` domains only → `advertisement_observations`) followed by batch & job `finalize()` before committing.
5. **Failure/Timeout/Cancel Cleanup**: on transaction failure, Transaction 2 rolls back completely (zero partial batch writes). A short shielded cleanup transaction transitions `CollectorJob` to `failed` or `cancelled` with sanitized `error_code` (`COLLECTOR_TIMEOUT`, `COLLECTOR_CANCELLED`, `DATABASE_ERROR`, `QUOTA_EXCEEDED`, `CACHE_BUSY`, etc.), and `asyncio.CancelledError` is always re-raised.

## 3. Idempotency & Atomic Upsert Guarantees

- **Advertisements**: unique `(platform, library_id)`. `xmax = 0` accurately distinguishes inserts vs updates; older snapshots (`excluded.last_seen_at < advertisements.last_seen_at`) never overwrite newer data; `NULL` values never overwrite valid data; `(start_date, end_date)` and `(impressions_min, impressions_max)` preserve DB check constraints; `first_seen_at` is always preserved; same ad across providers creates one `advertisements` row and distinct `(advertisement_id, provider)` provenance rows.
- **Cache hit / stale safety**: when `cache` is `"hit"` or `"stale"` without an explicit `source_observed_at`/`source_updated_at`, `advertisements.last_seen_at` never advances to wall-clock receipt time, and `observation_fingerprint` omits receipt time so re-reading cache creates zero duplicate observation scans.
- **Creatives & Domains**: temporary/signed CDN URLs (`fbcdn.net`, `cdninstagram.com`, query token markers) are stored with `media_url=None`, `media_url_kind="temporary"`; `data:` base64 is rejected; media is never downloaded; perceptual hashes are never fabricated; distinct ads sharing media remain separate records. Landing domains are extracted offline (`normalize_product_domain`) excluding Facebook/Instagram/tracking redirectors, persisted as `"unverified"` without network fetches, and never linked in `advertisement_domains` unless already `"verified"`.

## 4. Batch Query Count Benchmark (PostgreSQL 17 Local)

Measured against isolated loopback PostgreSQL 17 (`toolnet_ads_search_test`) using SQLAlchemy `before_cursor_execute` event counting across the complete `CollectorService.ingest_ads` flow (claim TX + full batch upsert across fanpages, advertisements, sources, creatives, domains, observations + finalize):

| Batch Size | Total SQL Queries | Duration (ms) | Inserted | Scaling |
|---:|---:|---:|---:|---|
| 5 ads | 11 | 161.36 | 5 | O(1) |
| 25 ads | 11 | 148.43 | 25 | O(1) |
| 100 ads | 11 | 407.03 | 100 | O(1) |

Zero N+1 query scaling was observed between 5, 25, and 100 records.

## 5. Verification & Test Results

- **New tests added**:
  - `tests/fixtures/collector.py`: synthetic offline collector fixtures and mock source policies.
  - `tests/unit/test_collector_policy_and_prep.py`: configuration defaults/bounds, fail-closed `SourcePolicyRegistry`, retention metadata, domain normalization/exclusions, batch deduplication, creative/fanpage sanitization, invalid record skip reasons.
  - `tests/unit/test_collector_service.py`: disabled/offline fail-closed checks, policy & page budget enforcement, DB-not-held-during-HTTP sequencing, Mode A zero-Gateway ingestion, Gateway error mapping (`QUOTA_EXCEEDED`, `CACHE_BUSY`, `PROVIDER_UNAVAILABLE`, `ADS_GATEWAY_INVALID_RESPONSE`) without retries/secret leaks, timeout/cancellation lifecycle, DB rollback failure marking.
  - `tests/integration/test_collector_postgres.py`: real PostgreSQL 17 verification of new insert, conditional update, older snapshot protection, multi-provider provenance, null protection, cache-hit/stale observation deduplication without advancing `last_seen_at`, verified vs unverified domain linking, separate creative storage across distinct Library IDs, concurrent same-key claim rejection (`DuplicateCollectorJobError`), concurrent overlapping-ad atomic upserts, idempotent job & batch replay, partial/all-invalid batch handling, transaction rollback, and O(1) SQL query count check.
- **Static & boundary checks**:
  - `ruff check backend tests migrations`: **All checks passed!**
  - `mypy backend`: **Success: no issues found in 105 source files**; new test/fixture files: **Success: no issues found in 4 source files**.
  - Import boundaries & offline imports: `103` `backend.app.*` modules imported offline with socket/DNS blocked; **0 runtime circular imports**; zero direct SQL in `services/collector` and zero reverse imports in `repositories`.
- **Full pytest (single final run with isolated local PostgreSQL 17)**:
  - **`690 passed, 0 skipped`** in **41.63s** (`660` baseline + `30` new tests; 1 existing `StarletteDeprecationWarning` from `fastapi.testclient`).

## 6. Blockers & Remaining Limits

- **Live provider / Neon writes not executed**: all tests used synthetic fixtures, `httpx.MockTransport`, and local loopback PostgreSQL 17; `COLLECTOR_ENABLED=false` and `COLLECTOR_LIVE_REQUESTS_ENABLED=false` remain off by default, and no ads were written to Neon.
- **Verified source storage policies**: `SourcePolicyRegistry` defaults fail-closed (`storage_right="denied"`) for every provider until verified commercial/storage contracts exist.
- **Deferred to TASK 06.3 / 06.4 & later tasks**: local-first search orchestration & Vietnamese FTS/pg_trgm evaluation (TASK 06.3, NEXT), retention cleanup/TTL enforcement & worker runner (TASK 06.4), cross-ad creative clustering (TASK 07), domain verification/analyzer (TASK 08), and customer/admin UI/auth (TASK 15–18).
