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

## Final live acceptance — 2026-12-04

**Result: successful LIVE supplementation remains BLOCKED by the existing source/country grant.** The production acceptance at 11:13:56–11:14:11 UTC (18:13–18:14 UTC+7) exercised deployed release `809a5ce`. It opened exactly one saved Meta ad with no media: Library ID `1511157164448311`, Page ID `272543695938976`, Quý Ông Việt Tiến, PL. No source code or production configuration changed, and no test suite was rerun.

### Permission and budget preflight

- Search runtime grants Meta Official PL transparency storage for one day, without creative/CDN media URLs. The supplemental ToolzerHub grant permits VN metadata and creative/CDN URLs for 30 days. It does not authorize fresh PL supplementation. The ad country was preserved.
- The deployed ADS Search Gateway key was enabled, unexpired and had `ads:details`, `ads:page`, `ads:search` and `providers:read`. Gateway provider capability metadata included ToolzerHub `meta_ad_details`.
- Read-only Gateway Neon accounting showed the principal authorized ToolzerHub group with `upstream_remaining=55`, `requests_used=44` and `requests_reserved=0`. Its last quota synchronization was 09:54:00 UTC; acceptance did not refresh provider account metadata. Other authorized ToolzerHub groups recorded 100 remaining each. These are recorded balances, not a new provider quota probe or permission to rotate keys.
- Read-only Render settings confirmed `DAILY_REQUEST_LIMIT=provider_quota`, `MAX_REQUESTS_PER_JOB=3`, `PROVIDER_MAX_ATTEMPTS=1`, `PROVIDER_ALLOW_OVERAGE=false` and LIVE enabled. Customer usage reported 0/2 daily refresh units used before and after, and the current customer-wide Search daily Gateway bucket was absent before and after. No quota reservation or reset was needed.

### Public UI, one attempted enrichment and reopening

Chromium used the existing operator account through the customer login at `ads.toolnet.tech`, with a 390 × 844 viewport. The browser left the UI enrichment request unchanged (`source=auto`, `cache_only=false`) and permitted it only for this Library ID. No manual enrichment button or search submission was made. Browser external asset requests were blocked; the selected ad had no media URLs to test.

| Visit | Page / enrichment HTTP | Backend result | Gateway HTTP calls | Provider upstream requests |
| --- | --- | --- | --- | --- |
| First open | 200 / 200 | `skipped_source_permission`, `enrichment_attempted=true` | 1 cache-only Details probe | 0 |
| Reopen immediately | 200 / 200 | `refresh_pending_or_cooldown`, `enrichment_attempted=false` | 0 | 0 |

The first request selected the non-Meta supplemental provider, found no Gateway Details cache entry and stopped at the source-country permission gate, before customer budget reservation or a fresh Gateway operation. There was **one enrichment attempt and zero dispatched LIVE jobs**. No Meta Official request, automatic retry or fallback was made. The settled refresh lease expires at `2026-12-04T11:19:07.362060Z`, 300 seconds after denial. Reopening reused the authorized Neon ad under that cooldown. This verifies stored-data reuse and suppression of another call; **it does not verify a Gateway enrichment cache hit**.

### Before and after

| Field | Before | After |
| --- | --- | --- |
| Library ID | `1511157164448311` | Same |
| Page ID | `272543695938976` | Same |
| Page / country | Quý Ông Việt Tiến / PL | Same |
| Image/video media | Empty list | Empty list |
| Thumbnails | None | None |
| CTA / CTA text / CTA type | Missing | Missing |
| Landing Page | Missing | Missing |
| Creative variants / confirmed variant count | Missing | Missing |
| EU total reach | 3, `meta_official` | Same |
| Details check / unified detail contract | Missing | Missing |
| Meta source retention expiry | `2026-12-05T09:45:29.037909Z` | Same |

The public detail DOM showed the same Library ID, Page ID, Fanpage and EU Reach 3. It displayed “Nguồn không cung cấp media” and “Nguồn chưa trả danh sách phiên bản có thể truy xuất.” Both visits had no horizontal overflow. Missing CTA/landing/variants remained absent in the detail API; no substitute values were invented.

Read-only snapshots verified the dedicated Search Neon database `toolnet-ads-search` at revision `c3e8f1a4b902`. The selected advertisement row, source rows, observations and creative rows were identical before and after. The stored-data inventory remained 31 ads, 77 observations, 810 creative references and 18 Fanpages. Source expiry was not extended. No new enrichment data was persisted because the permission gate denied fresh collection; therefore successful payload identity matching, supplemental media persistence and media rendering remain unverified.

### Credits and acceptance boundary

Gateway Neon `toolnet-ads-api` retained 80 usage rows with no new usage IDs and a **zero credit delta**. Authorized ToolzerHub remaining balances stayed 55/100/100, with no reservations or quota synchronization changes. Search retained 95 usage rows, 88 customer units and 7 previously recorded upstream calls. The customer's search usage stayed 1/100 for the day and refresh usage stayed 0/2. One cache-only Gateway HTTP request is not an upstream provider credit.

All six production application containers were healthy. No code defect was observed in this case. There was no source grant expansion, credential change, paid overage activation, quota reset, migration, deployment or full-suite run. Complete positive LIVE acceptance requires an applicable supplemental source grant for a saved ad that is actually missing media; this run does not claim that acceptance.

Private before/after Neon and Gateway snapshots, Render settings, browser request/result records, DOM text and mobile screenshots are retained on the VPS at `/var/lib/ads-search/smart-enrichment-20261204/final-live-acceptance/` (directory 0700, files 0600), outside Git. No credential, database URL or runtime payload is added to the repository.
