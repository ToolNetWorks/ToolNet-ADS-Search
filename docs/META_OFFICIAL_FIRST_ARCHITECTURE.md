# Meta Official First Architecture — 2026-12-04

**Status: Meta LIVE, Neon persistence and five production detail pages verified. Full acceptance remains limited by missing Gateway media evidence and physical expiry cleanup; the operator elected to retain the existing token.** Commit `2d96323` was already deployed before this final acceptance. Its earlier authorized Meta request succeeded; this acceptance uses saved data, public customer pages, Gateway cache-only reads and offline tests. It adds no provider LIVE calls, migration or quota reset.

## 1. Source priority

| Market / condition | Primary path | Supplemental path |
|---|---|---|
| EU member state or `GB`, `provider=auto`, no cursor, live enabled, valid token | Direct Meta Official `GET /v27.0/ads_archive` | One non-Meta Gateway request only when a data group is missing |
| Vietnam or any unsupported market | ToolNet ADS API Gateway | None by default |
| Direct Meta timeout, expired token, unavailable or malformed response | Gateway fallback with a non-Meta provider | — |
| Explicit `provider=meta_official` | Direct Meta | Typed failure; no silent source switch |
| Cache-only read | Neon/local search first, then Gateway cache | — |

The customer's country is never rewritten to an EU market. The direct path is deliberately limited to the Meta Ads Library transparency markets; Vietnamese commercial ads continue through the Gateway.

## 2. Backend modules

- `backend/app/providers/meta_official/client.py`: one bounded authenticated GET to the pinned Graph endpoint. No retry. 4 MiB response cap. Typed authentication/timeout/unavailable/invalid-response errors.
- `backend/app/providers/meta_official/normalization.py`: maps documented `ads_archive` fields into the shared `NormalizedAd` contract; drops invalid identities, token echoes and credential-bearing snapshot URLs.
- `backend/app/providers/usage.py`: context-local attribution for `meta_official` and `gateway` outbound attempts, including cache-only reads.
- `backend/app/services/search/provider_routing.py`: cache-first routing, EU/UK eligibility, bounded single-flight, in-process page cache, non-Meta supplement and Gateway fallback.
- `backend/app/services/search/enrichment.py`: 11 missing-data groups and identity-safe per-field merge.
- `backend/app/services/search/service.py`: optional injected routing; the legacy Gateway-only behavior remains when no router is supplied.
- `backend/app/services/search/orchestration.py`: reports `data_source=meta_official`/`hybrid`, supplemental cache state and direct-archive scope notes.
- `backend/app/services/search/customer.py`: on-demand detail enrichment remains bounded; direct Meta ads request non-Meta Gateway details and never fan out details across a result page.
- `backend/app/repositories/ad_search.py`: valid Meta Official field values are preferred over other providers without overwriting an existing value with null.

## 3. Fields requested from Meta

`id`, `page_id`, `page_name`, `ad_creative_bodies`, `ad_creative_link_titles`, `ad_creative_link_descriptions`, `ad_creative_link_captions`, `ad_snapshot_url`, `target_ages`, `target_gender`, `target_locations`, `eu_total_reach`, `age_country_gender_reach_breakdown`, `beneficiary_payers`, `total_reach_by_location`, `publisher_platforms`, `ad_delivery_start_time`, `ad_delivery_stop_time`, plus documented `ad_creation_time`, `languages`, `currency`, `impressions`, `spend` and `estimated_audience_size`.

The snapshot URL is rebuilt as `https://www.facebook.com/ads/archive/render_ad/?id={library_id}`; a Graph URL carrying an access token is never stored or returned.

## 4. Cache, quota and performance

- Existing Neon/local search remains first. No new database or migration.
- Identical routed requests are coalesced in-process; the pending map is bounded to 128 entries.
- The routed page cache is bounded to 32 pages and is enabled only for a `storable` or `temporary_cache_only` `meta_official` policy. Durable Neon persistence continues to require the existing operator `COLLECTOR_SOURCE_POLICIES_JSON` grant.
- At most one supplemental Gateway request is made for a direct page, and only when a missing-data group exists. Details are still single-ad/on-demand; there is no batch Details call.
- FREE 100 searches per cycle, Gateway `MAX_REQUESTS_PER_JOB=3`, `PROVIDER_ALLOW_OVERAGE=false` and the existing daily Gateway budget gate are unchanged.
- Per-request counts are returned as `meta_official_requests_made` and `gateway_requests_made` and logged with provider/operation/cache-only. The existing subscription usage ledger remains the customer-facing quota source.

## 5. Configuration

```env
META_OFFICIAL_ENABLED=true
META_API_VERSION=v27.0
META_API_BASE_URL=https://graph.facebook.com
META_ACCESS_TOKEN=
```

`META_ACCESS_TOKEN` is a `SecretStr`; it is never returned by the API, written to logs, embedded in a URL or committed. The base URL is a pinned `Literal` and the version is pattern-validated. `ADS_LIVE_REQUESTS_ENABLED` remains the live-call switch, so a configured token alone does not start provider traffic.

To persist direct Meta data into Neon, the operator must add a verified `meta_official` entry to `COLLECTOR_SOURCE_POLICIES_JSON` (for example with the existing `storable`/`temporary_cache_only` contract). Without that grant, direct results remain temporary/display-only and the in-process page cache is disabled. No default permission was invented.

## 6. Verification evidence (offline)

- Full pytest: **1091 passed, 94 skipped, 1 existing warning** (the skips are the existing PostgreSQL integration suite without `TASK_06_1_TEST_DATABASE_URL`).
- Unit suite: **1059 passed**.
- New tests: **39** covering Meta transport parameters, bearer-only token handling, malformed rows, typed failures, routing eligibility, country isolation, cache-first, single-flight, Gateway fallback, missing-field supplement, Library/Page identity merge, null protection, provider selection and usage attribution.
- `ruff check backend tests migrations`: clean.
- Scoped `mypy` on 10 changed production modules: clean.
- Offline import/startup smoke: `create_app()` exposes 88 OpenAPI paths without network I/O.

## 7. Production acceptance, 2026-12-04

The retained prior deployment evidence records six healthy containers running `2d96323`, and the Meta request at `09:45:27 UTC`: `GET /v27.0/ads_archive`, query “Áo Thun”, country PL, HTTP 200, ten source ads and five persisted ads. The supplemental Gateway search was cache-only, HTTP 200, cache miss and zero provider LIVE attempts. That request was not repeated.

Authenticated Chromium visited each existing `ads.toolnet.tech/ads/{library_id}` page and compared its API response and rendered content with the saved source facts:

| Library ID | EU Reach | Target ages / gender | Target locations | Country-age-gender rows | Payer / beneficiary |
|---|---:|---|---:|---:|---|
| `1511157164448311` | 3 | 20–65 / All | 1 (Worldwide) | 3 | VTIEN STORE |
| `1162309069533431` | 5 | 20–65 / All | 1 (Worldwide) | 5 | VTIEN STORE |
| `1145889134485904` | 312 | 25–65 / Women | 8 | 46 | JKVN 88 |
| `1668470861428040` | 17 | 21–65 / Women | Not supplied | 13 | HỘ KINH DOANH CỬA HÀNG THỜI TRANG YÊU MÀU HỒNG |
| `2357664915071541` | 1 | 21–65 / Women | 5 | 1 | HỘ KINH DOANH CỬA HÀNG THỜI TRANG YÊU MÀU HỒNG |

All five pages and detail API reads returned HTTP 200. Pagination exposed all 68 demographic rows; choosing every supplied country exposed age and gender charts. The 390 px viewport had no page overflow. Targeting and observed delivery remain separate: a Women targeting selection can coexist with source-reported male delivery cells. No missing targeting location, zero demographic cell, global reach or spend was invented. EU reach stays separate from UK and demographic totals.

These five records contain no images/video, CTA, landing URL or creative variants. The source did not provide them. Identity-bound Gateway Details cache probes for all five returned cache miss. Two cache-only batches were sent because the first batch's local result parser encountered structured log lines; all ten requests were guarded against LIVE dispatch and no provider LIVE request was made. The existing UI requests detail enrichment with `cache_only=true`, using stored data during cache miss or refresh cooldown. Offline merge coverage verifies both image and video URLs, CTA, landing and variants from an identity-matched Gateway row, preserving the Meta reach and per-field source ownership. Actual successful supplementation for these five ads is not claimed.

The shared relevance guard now excludes styling, compatibility and free-gift references from offered-product evidence. The baggy ad `1145889134485904` remains accessible by ID but no longer qualifies for “Áo Thun”; its opening mentions a shirt only as styling advice. Both shirt-titled Polo ads and both sets explicitly containing a shirt remain eligible. Exact matching and the Analytics Engine are unchanged. This remains a bounded text heuristic, not universal semantic classification.

Initial read-only Neon inventory: database `toolnet-ads-search`, revision `c3e8f1a4b902`; 31 ads, 77 observations, 810 creatives, 19 fanpages, 14 users, 20 subscriptions and 94 usage ledger entries. Initial usage totals were 87 customer units and 7 recorded upstream requests from earlier work. Post-deploy acceptance submits one public strict-local search with a stable idempotency key: customer units increase to 88 and ledger entries to 95; recorded upstream requests stay at 7. Every other listed count and all five Meta source rows remain unchanged. No quota is reset or replenished.

## 8. Source-storage review

Reviewed official sources on 2026-12-04:

- [Ad Library API](https://www.facebook.com/ads/library/api/) and [Archived Ad v27.0 fields](https://developers.facebook.com/docs/marketing-api/reference/archived-ad/): commercial archive coverage is EU/UK; `eu_total_reach` is EU-only. Meta's one-year archive availability does not grant Search one year of retention or unrestricted redistribution.
- [Platform Terms](https://developers.facebook.com/terms/dfc_platform_terms), last updated 2026-02-03: permitted purpose and sharing (3), retention/deletion (3.d), content rights (2.c), privacy policy (4), providers/clients (5) and token/data security (6) remain relevant. [Section 3.e exceptions](https://developers.facebook.com/terms/3e/) lists Messenger, lead and Shops user data; it does not list Ad Library data. No exemption or blanket resale license is inferred.

| Scope | Runtime permission | Retention / media |
|---|---|---|
| Meta Official PL | Operator-authorized transparency metadata | One day, no creative/CDN URL storage, no media copies |
| Other 26 EU states and GB | Technical routing candidates; outside current Meta country grant | No durable Meta storage grant; not live-accepted |
| VN / other commercial markets outside this route | Gateway | Each actual provider's existing country and media grant applies |
| ToolzerHub supplement for these five PL ads | Outside the normal VN grant; the separate Webshare publication is bound to another ad/observation | Does not authorize storing or displaying PL media for these five ads |

All five Meta source rows have `until_expiry`, with expiry `2026-12-05T09:45:29Z`. Country checks allow PL and deny DE/GB/VN. A local query evaluated two days later returns no expired Meta ad. `ADS_RETENTION_CLEANUP_ENABLED=false`: expiry prevents reads but physical purge has not been accepted or executed. Enabling a global destructive cleanup was outside this acceptance's data-preservation scope. Privacy/redistribution/client-contract and source-request deletion evidence was not supplied, so full terms compliance is not certified. Keep the narrow grant and complete that evidence before expansion.

## 9. Verification and remaining work

- Focused search/routing/enrichment/policy suite: 177 passed.
- Final full offline pytest after the relevance source fix: **1107 passed, 94 skipped**, one existing Starlette warning. PostgreSQL tests remain skipped without an isolated test database. The full run was required for the code change; documentation-only acceptance would not require it.
- Scoped Ruff and Mypy pass; offline startup exposes 88 paths; DAG checks cover 282 modules with zero cycles/boundary violations; tracked-file scan reports zero findings.
- No customer page/layout, Analytics Engine or ToolNet ADS API change, migration, Neon data deletion or quota reset occurred.

Code commit `3d7bebe` was pushed to `origin/main` and deployed on backend/collector/tracker. The runtime relevance module's SHA-256 matches the committed source. Frontend/admin retain the unchanged `2d96323` images. All six containers are healthy; public health/ready/login return HTTP 200 in Chromium. After deployment, all five detail pages pass exact table-cell and country/age/gender chart-value comparisons. Public `POST /api/v1/search/local` for “Áo Thun”, PL returns HTTP 200 with exactly `1162309069533431`, `1511157164448311`, `1668470861428040`, `2357664915071541`, `upstream_attempted=false` and zero Gateway requests. The excluded baggy record remains readable by ID. Application logs after deployment contain only cache-only Gateway attempts and no Meta or Gateway LIVE attempts. General Python urllib probes receive an edge HTTP 403, while Chromium and loopback readiness pass; no edge-security configuration was changed.

Remaining limits: successful real Gateway media supplementation; LIVE fallback and EU/UK markets beyond PL; physical expired-source purge and applicable usage/sharing evidence. The operator's final instruction is to keep the existing token, so revocation/replacement was not performed and is not claimed as complete. No new provider LIVE traffic is authorized by this report.

For a later token replacement, the prepared private helper can be used in a root SSH terminal:

```sh
/root/ToolNet-ADS-Search/.venv/bin/python /tmp/opencode/meta-official-first-20261204/configure_meta_token.py
```

It requires an interactive terminal, uses hidden input, rejects the existing token, preserves mode 0600, emits no secret and performs no network call. The operator must issue a new token and revoke the exposed one in Meta; this workspace has no authenticated Meta account-management session to do that. After entry, recreate backend/collector/tracker and verify their credentials match without printing values. A replacement or revocation is not claimed until verified.
