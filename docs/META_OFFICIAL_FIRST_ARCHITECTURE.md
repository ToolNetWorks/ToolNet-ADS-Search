# Meta Official First Architecture — 2026-12-04

**Status: IMPLEMENTED OFFLINE / LIVE ACCEPTANCE PENDING.** No real Meta Graph request, Gateway request, credit consumption, Neon migration, quota reset or VPS deployment was performed for this change.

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

## 7. Not live-accepted

The following remain unverified and are release gates:

1. A real Meta `ads_archive` response with a valid `META_ACCESS_TOKEN`.
2. EU/UK market behavior and field availability under the live token.
3. Gateway fallback behavior when the token expires or Meta times out.
4. A configured `meta_official` source policy and actual Neon persistence/read-back.
5. VPS deployment and customer-facing acceptance.

No claim is made that any of the above passed. Deploy only after explicit authorization and after the live checks above.
