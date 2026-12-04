# Crawl Ads integration — 2026-12-05 (UTC+7)

**Implemented and live-verified for authorized VN search/Page/detail, media persistence and cache reopening.** The prior uncommitted Smart Enrichment acceptance documentation is preserved. EU/UK routing and the customer interface remain in place; no new database, service, migration or frontend build is required. The final deployed image and verification are recorded below.

The adapter uses the running Crawl Ads 1.0 OpenAPI contract at `http://127.0.0.1:8090/openapi.json`. All six requested GET endpoints exist and require `X-API-Key` or Bearer authentication. Search/Page accept `include_details=false`; detail returns a full document containing creative and regional transparency. No source in the Crawl Ads or ToolNet ADS API repositories is modified.

The implementation adds `providers/crawl_ads/` and a routing module in the existing Search domain. VN prefers the independently authorized Crawl source; EU/UK retains Meta Official. Source policy, customer budgets, local reads, PostgreSQL detail lease, Collector and Neon remain authoritative. Complete results skip supplementation; missing fields use the non-Meta Gateway under its own grants. Cache-only means local adapter memory for Crawl, whose published API lacks a cache-only parameter. Search never fetches Details for each result.

## Contract and implementation

| Operation | Verified REST endpoint | Integration behavior |
| --- | --- | --- |
| Keyword search | `GET /v1/meta/ads/search` | VN first when authorized, `include_details=false` |
| Ad detail | `GET /v1/meta/ads/{library_id}` | One full document during lazy detail enrichment |
| Transparency | `GET /v1/meta/ads/{library_id}/transparency` | Supported client operation; not fanned out after full detail |
| Creatives | `GET /v1/meta/ads/{library_id}/creatives` | Supported client operation; not fanned out after full detail |
| Page ads | `GET /v1/meta/pages/{page_id}/ads` | Existing customer Page-ID search, `include_details=false` |
| Page discovery | `GET /v1/meta/pages/search` | Supported client operation; existing customer fanpage-name search remains on ad search |

The single cached Settings accessor exposes `CRAWL_ADS_ENABLED`, `CRAWL_ADS_BASE_URL`, `CRAWL_ADS_API_KEY` (SecretStr), timeout and bounded cache TTL. The API key is sent only as a header to a configured internal IP address. Redirects and transport retries are disabled. A response body is limited to 4 MiB; local wire cache is limited to 64 entries/8 MiB, and normalized routing cache to 32 query results. Concurrent equivalent requests share their result; data traffic is serialized within the provider and has an overall timeout. `/ready` is checked before each uncached data request. Cache-only calls never use an undocumented parameter or cause a new crawl.

Search and Page results are normalized and deduplicated by Library ID. A conflicting Page ID is rejected; detail and supplementary merge require both IDs. Crawl content, media, CTA, actual DCO cards, group identifiers, EU/UK totals and country/age/gender cells map to the existing models. Group counts are not asserted as variant counts. Missing values remain unknown; zero and false remain supplied. Regional totals are never added across sources. Gateway supplementation preserves existing Crawl facts and original source expiry, including when Crawl is unavailable. Automatic Gateway tracking does not send `crawl_ads` records back through Gateway.

## Offline verification (synthetic / isolated PostgreSQL)

Coverage includes six endpoint contracts, key isolation, forbidden recipient URLs, source-country gates, not-ready/down fallback, immediate 403/278/circuit stop, twelve concurrent requests, cache reuse, identity mismatch, cursor binding, normalized media/variants, separate EU/UK reach, null demographic cells and persisted source ownership. The PostgreSQL test writes a synthetic Crawl detail into the existing schema, preserves original source facts/expiry and verifies a second open makes no HTTP call. A separate fallback test ensures Gateway cannot replace existing Crawl facts.

Initial affected suites passed **139 tests**. After the fallback ownership guard was added, **69 focused tests** passed, including the existing process-group test. Full regression initially passed **1,253 tests**. A later full run had **1,252 passed / 1 failed** in pre-existing `test_process_group_kills_descendants`: immediately after cancellation the child was observed as running before its SIGKILL state settled. No media code/test was changed. The final full run passed **1,254 tests, 0 skipped**, one existing Starlette/httpx deprecation warning, in **174.51 seconds**.

Ruff passes across backend/tests/migrations. Scoped Mypy passes on 10 production source files. Offline application startup exposes the existing **88 paths**, with **286 modules**, zero static import cycles and zero layer violations. Known-secret and runtime-artifact scans include new untracked integration files. These results do not represent live fallback, a live 403 test or a circuit-breaker reset; those cases are mocked intentionally.

## Live internal checks

At 16:48 UTC on December 4 (23:48 UTC+7), the running `/health` and `/ready` returned 200; readiness included `upstream_access_available=true`. Authenticated `/metrics/summary` returned 200. Existing operator/server configuration confirmed GraphQL access had been restored; this integration did not clear any circuit state, change proxies or modify Crawl Ads.

A bounded probe at 16:57–16:58 UTC used four Crawl REST data GETs: one VN keyword search (`Áo thun`, limit 3), one full detail, then that ad's creatives and transparency views. Search returned three IDs. Shopee Library ID `2031257147575410`, Page ID `1557782724478208`, returned six media and six actual DCO variants, CTA `Install now` and a landing URL. Both subviews returned the same Library ID and collected timestamp as the full document, with identical source-fetch records: the service reused its document. EU/UK reach was absent for this ad and stayed null.

The returned three ads did **not** pass ADS Search's existing product filter for `Áo thun`; therefore this probe does not establish relevant keyword results in the public search interface. The filter was retained. The positive public integration acceptance used an explicit Page ID, which has no keyword relevance ambiguity. Page discovery (`/v1/meta/pages/search`) is covered by mocked contract tests, not a separate live invocation.

## Deployment and public-site acceptance

The existing host nginx forwards only the approved GET paths and readiness from `172.31.254.1:8092` on the private Docker auth bridge to `127.0.0.1:8090`. Config validation and reload succeeded; the old backend container reached readiness through this path before rollout. Crawl Ads retains its original loopback listener. No public location forwards Crawl Ads, and there is no new container/service.

The root-owned mode-0600 file `/var/lib/ads-search/crawl-ads.env` supplies the existing service credential, timeout/cache settings and an explicit `crawl_ads` grant for demand-driven public VN data, one-day retention, creative and approved CDN URLs. Existing Meta PL/one-day and ToolzerHub VN/30-day grants are unchanged. Source privileges do not include fresh Crawl collection for EU/UK.

The existing backend image was built and backend/collector/tracker recreated; frontend/admin/nginx container images were retained. A real customer browser at `ads.toolnet.tech` submitted exactly one Page-ID search (limit 1), then opened and reopened its detail:

| Step | Result | Crawl data HTTP | Gateway HTTP | Meta Official HTTP |
| --- | --- | --- | --- | --- |
| Search Page `1557782724478208`, VN | 200, one persisted ad | 1 | 2 (cache miss + supplemental Page operation) | 0 |
| Open detail `1421805025660719` | 200, `succeeded_details` | 1 | 2 (cache miss + supplemental Details operation) | 0 |
| Reopen detail immediately | 200, `cached_details`, no enrichment attempt | 0 | 0 | 0 |

The page and full detail share Library ID `1421805025660719` and Page ID `1557782724478208`. The source-owned public data is:

| Field | Page search | After lazy detail |
| --- | --- | --- |
| Fanpage | Shopee | Shopee |
| Title | Shopee Flash Sale Giảm Đến 50% | Preserved |
| Media | 2 image references from authorized Crawl/Gateway observations | Same 2 |
| Thumbnail | Supplied by Gateway | Preserved |
| CTA | Install now | Preserved, Crawl owner |
| Landing Page | Supplied | Preserved |
| Creative variants | No list supplied | No list supplied |
| Collation count | 1 | 1, not a variant count |
| EU Reach | Missing | 3, owned by `crawl_ads` |
| UK Reach | Missing | Missing |
| Demographics | Missing | Three country/age/gender rows: ES 45–54 male 1; FR 65+ male 1; FR 65+ female 1 |

The 390-pixel detail rendered the same IDs, title, CTA, landing link and EU Reach 3. Four images (including other page/profile images) loaded on each visit, and approved Meta CDN requests returned HTTP 200. There was no horizontal overflow. The lack of variants on this separate ad is source data, not a failed conversion or an inferred count. The live six-variant evidence belongs to `2031257147575410` above.

Read-only Neon verification confirmed `toolnet-ads-search`, revision **`c3e8f1a4b902`**, with no migration. The public flow changed inventory **31 → 32 ads**, **77 → 81 observations**, **810 → 812 creative references**, **18 → 19 Fanpages**; users remained 14 and subscriptions 20. The accepted ad has one Crawl image and one Gateway image, separate source observations with `storage_record` projections, and both source grants/expiry. EU Reach 3 and the demographic rows are persisted in the Crawl detail observation. Opening again did not change returned media or make another provider call.

## Usage and limitations

Gateway recorded exactly two fresh successful ToolzerHub requests, one `meta_page_ads` and one `meta_ad_details`, and no fresh Meta Official call. ToolzerHub remaining quota changed **55 → 53**, requests used 44 → 46, reservations stayed zero. SerpApi quota and Meta Official usage were unchanged. The two Gateway usage rows have **`credits_used=null`**: aggregate coalescing still displays zero, so a precise billable credit amount is **not supplied**; it must not be reported as zero cost. No paid overage or quota reset was performed.

Search ledger changed 95 → 100 rows: one customer search unit, two refresh units and two zero-unit attempt records. These existing Search attempt records count the two fresh routed operations; they are not a full provider HTTP ledger. Actual Crawl/Gateway HTTP counts are exposed separately and recorded in the acceptance table. The independent internal probe used four Crawl data GETs; the public flow used two more. No live failure was induced and no external source code, credential or proxy configuration was changed.

Positive UK Reach/targeting/payer mapping is verified with synthetic data. The public accepted ad supplies EU Reach and demographics but not UK Reach or payer/beneficiary; the integration leaves those missing. EU/UK Meta Official routing is retained and tested offline, without repeating a production Meta archive query. Existing social-video URL limitations and deferred SePay remain unchanged. Relevant VN keyword retrieval quality remains a source-dependent limitation.

Private OpenAPI, response snapshots, browser/API/DOM records, screenshots, build/deploy logs and read-only database/usage evidence are retained in `/var/lib/ads-search/crawl-ads-integration-20261205/` (directory 0700, files 0600), outside Git. No API key, database URL or runtime payload is committed.

## Final deployment verification

Final source image **`toolnet/ads-search-backend:crawl-ads-0dcc198889`** built and deployed to backend/collector/tracker. All six production application containers are healthy. Hash comparison confirmed all **287 backend Python files** in the container match this workspace. Full regression is **1,254 passed**. At 17:11:55 UTC (00:11:55 December 5 UTC+7), the final image served the public detail HTTP 200 with `cached_details`, the same IDs, EU Reach 3, two media references and **0 Crawl/0 Gateway HTTP calls**. Frontend stayed at `809a5ce`, Admin at `2d96323`; no UI rebuild or migration occurred. Implementation is uncommitted; no Git push is claimed.
