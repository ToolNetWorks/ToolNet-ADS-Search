# Smart Data Enrichment — 2026-12-04

The existing modular monolith now checks the non-Meta Gateway cache before supplementing a direct Meta archive page. An explicit cache miss can make one fresh supplemental Search/Page request; customer budgets, source/country permission and the live switch still apply, and Gateway owns provider quota. A cache outage returns the available Meta result. Search does not call Details for each result.

The unchanged detail interface uses the same bounded enrichment endpoint. Neon remains first, followed by the shared PostgreSQL refresh lease, Gateway cache and, if permitted, one fresh Details/Page request. Explicit cache-only requests and stored-data responses during permission/quota/failure/cooldown remain available. Direct Meta records select a non-Meta provider; automatic Gateway tracking excludes direct Meta targets.

## Merge and persistence

- Both Library ID and Page ID must match. Null/empty additions cannot replace valid Meta facts; zero and false remain supplied values.
- Missing-data checks include actual creative variants, Fanpage profile details, expected video and missing video thumbnails. Image-only ads do not need an invented video.
- Existing field and media URL ownership survives subsequent merges. Additional media and thumbnails can supplement an existing creative.
- Collector saves supplemental source partitions under their existing country/media grants. It does not re-ingest the original Meta facts during Details supplementation. Reopening an attested or unattested cache response cannot extend an existing source expiry.
- FREE search metering, provider quota mode, maximum three requests/job, paid overage disabled, Analytics V3 and the visual interface are unchanged. No schema migration, account/plan rewrite or quota reset is included.

## Retention

Collector stores a bounded normalized `storage_record` projection, version 1, in the existing observation metadata. This is source-owned data, not a raw provider payload. It includes the canonical advertisement and Fanpage fields needed to rebuild a shared row safely after a provider expires.

The existing retention repository removes expired source creatives, observations and tracking snapshots, invalidates dependent scoring/estimation/analytics, and deletes an ad only when no valid source remains. For mixed-source ads with complete surviving projections, it rebuilds canonical fields, normalized search text and Fanpage data, removes expired-only domain links and releases the expired source row. Legacy histories without complete projections keep the existing quarantine instead of guessing ownership. Their valid observations remain stored.

Deletion/rebuild candidates are locked with `FOR UPDATE ... SKIP LOCKED`; cleanup and ingestion do not concurrently overwrite the same ad. A dry run is read-only. Repeated cleanup is idempotent. The tracker invokes one bounded `MaintenanceWorker` pass when the existing retention switch is enabled; it does not start provider collection as part of cleanup. No migration or database reset is needed.

## Verification

The focused suite passed **104 tests**, including a real local PostgreSQL 17 run. Tests cover cache hit/miss, one simulated LIVE supplement, source/country/quota/live gates, identity mismatches, twelve concurrent routed requests, twelve concurrent PostgreSQL lease claims across connections, source ownership, Neon-compatible persistence/reuse, cache replay expiry, cleanup in both source-expiry directions and unchanged usage ledger counts.

Ruff passed across backend/tests/migrations; scoped Mypy passed on 17 changed production modules. Offline startup exposed 88 OpenAPI paths; the static dependency check covered 282 modules with no cycle or layer violation. Frontend and Admin passed typecheck, lint, Vitest (21 and 8 tests) and production builds. Repository secret scan returned zero findings.

The first full pytest attempt against the pre-existing local database failed 19 tests: that database contains 3,000 benchmark fixtures, and one unoverridden test dependency attempted to load production database configuration, which the offline socket guard blocked. Existing local data was preserved. Final full-suite verification uses a temporary isolated PG17 container with a schema-only copy and no production `.env` loading; no real database or quota is reset.

Final full pytest on the isolated PG17 instance: **1,219 passed, 0 skipped**, one existing Starlette/httpx deprecation warning, 178.50 seconds. The first isolated run found an ordering bug where removing the expired source could cascade metric evidence before analytics invalidation; cleanup now handles dependent evidence before releasing that source. All 32 affected integration tests and the final full suite pass. Backend and customer production Docker images also built successfully.

## Source scope and production preflight

Read-only production preflight verified `toolnet-ads-search`, revision `c3e8f1a4b902`: 31 advertisements, 77 observations, 810 creative references, 19 Fanpages, 14 users, 20 subscriptions and 95 usage rows. Usage totals are 88 customer units and 7 previously recorded upstream calls. FREE remains 100 searches per 30 days with no daily search limit. There are zero expired source rows at this preflight.

The current Meta storage grant remains PL/one day. Ordinary ToolzerHub storage remains VN/30 days. The separate published Webshare observation remains identity-bound. These grants do not authorize a fresh PL media request for the five existing Meta ads. This release neither widens grants nor makes a provider LIVE acceptance call; real provider supplementation remains unverified.

The retention dry run found no advertisement/observation/creative/snapshot/analytics deletions, one orphan Fanpage and nine completed collector jobs beyond the existing job retention window. Runtime activation and post-deployment inventory will be recorded below. A temporary test container is infrastructure for offline verification, not a new production project or Neon database.
