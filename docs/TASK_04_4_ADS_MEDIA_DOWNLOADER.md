# TASK 04.4 — Ultra-Lightweight ADS Media Downloader

Updated: 2026-12-02 (UTC+7)

Status: **DONE OFFLINE** (extension of TASK 04; no new database migration — schema remains at Alembic head `9e61a1f84c20`). **TASK 04 remains `IN PROGRESS` overall because TASK 04.3 live social endpoints/grants are still unverified; TASK 14 NEXT; progress 12/19.**

## 1. Ultra-Lightweight Delivery Model (Strict Constraints)

Only two delivery methods are implemented:

1. **`DIRECT_CDN_DOWNLOAD`**:
   - Reuses an existing valid HTTPS CDN URL from the normalized advertisement without proxying media bytes through the VPS.
   - Returns `http_status=200`, the validated CDN target URL, safe ASCII filename, original quality metadata, and zero backend credentials.
   - Never refreshes or re-queries ADS Search / provider APIs when the current CDN URL is still valid.
2. **`HTTP_302_REDIRECT`**:
   - Verifies source policy (`SourcePolicyRegistry`), `CdnHostGrant`, actor entitlement, file size limit, concurrency slot, and daily request quota, plus strict SSRF and open-redirect protections.
   - Returns HTTP `302 Found` headers (`Location` pointing strictly to the approved CDN host, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `X-ToolNet-Delivery-Method: HTTP_302_REDIRECT`, `X-ToolNet-Safe-Filename`) without leaking API keys or access tokens and without proxying bytes.

**Explicitly excluded (enforced by design and tests)**:
- Zero streaming proxy (`DOWNLOAD_UNAVAILABLE` fail-closed when CDN disallows direct download or 302 redirect; never falls back to proxy).
- Zero FFmpeg, zero encode/transcode, zero watermarking, zero upscale/downscale.
- Zero temporary files, zero background workers, zero pre-fetching, zero AI calls, zero permanent Neon/R2 media blob storage.

## 2. Architecture & Implemented Modules

- **Shared ownership, entitlement, quota & stats contracts (`backend/app/schemas/media_download.py`)**:
  - `MediaDeliveryMethod`, `MediaDownloadAssetKind`, `MediaUrlClassification`, `ClientDownloadCompletionState`
  - `MediaDownloadEntitlementSpec`, `MediaDownloadActorContext`, `MediaDownloadRequestRecord`, `MediaDownloadQuotaSnapshot`, `MediaDownloadUsageStats`, `MediaDownloadLease`, `MediaDownloadLedgerProtocol`
- **Media download domain package (`backend/app/services/media/downloads/`)**:
  - `exceptions.py`: `MediaDownloadUnavailableError` (`code="DOWNLOAD_UNAVAILABLE"` with sanitized `reason_code`/`reason`), `MediaDownloadEntitlementError` (`403`), `MediaDownloadQuotaExceededError` (`429`), `MediaDownloadConcurrencyError` (`429`), `MediaDownloadSizeLimitError` (`413`), `MediaDownloadValidationError` (`422`).
  - `schemas.py`: `CdnHostGrant` (fail-closed `allows_media_download=False` default), `MediaCandidateDescriptor`, `AdDownloadCapabilities` (TASK 17 UI contract), `MediaDownloadRequest`, `MediaDownloadResolution` (`build_http_302_headers()`).
  - `classifier.py`: reuses `parse_https_url` / `canonical_hostname` from `services.media.sources.security` and social permalink host sets from `services.media.sources.resolver`; distinguishes `direct_video_url`, `direct_image_url`, `thumbnail_url`, `snapshot_url` (`ad_snapshot_url` never treated as direct media), `social_post_or_reel_url`, `invalid_or_unsafe_url`; enforces highest original quality ordering (`video_hd_url` > primary video > `video_sd_url`; `original_image_url` > primary image > `resized_image_url`); detects expiration via `expires_at`, `expires`, `exp`, and Meta `oe` hex timestamps; generates traversal-safe filenames.
  - `ledger.py`: instance-scoped `InMemoryMediaDownloadLedger` tracking daily UTC limits, concurrency limits, pre-authorization rejections (which never consume quota), and distinguishing `authorized_requests_granted` from `reported_client_completions`.
  - `service.py`: `AdMediaDownloadService` with `inspect_ad_capabilities(...)` and `resolve_download(...)`, supporting Meta Official, ToolzerHub, RapidAPI, SerpApi, Facebook Data API, Instagram API, and TikTok API only when explicitly granted (`CdnHostGrant` + `SourcePolicyRegistry`).
  - `__init__.py`: 13 explicit public exports.

## 3. Roadmap Integration (TASK 16, TASK 17, TASK 18)

- **TASK 16 (Subscription & Limits)**: configurable `MediaDownloadEntitlementSpec` per subscription plan (`can_download_video`, `can_download_image`, `can_download_thumbnail`, `can_refresh_expired_media_url`, `daily_download_request_limit`, `max_declared_bytes`, `max_concurrent_requests`) without hardcoded pricing or limits; failed requests before authorization never consume daily quota.
- **TASK 17 (Customer Dashboard — ADS Card, ADS Detail, Favorites)**: `AdDownloadCapabilities` contract explicitly provides `has_video_download`, `has_image_download`, `has_thumbnail_download`, `can_copy_library_id`, `can_find_similar_ads`, `can_analyze_ad`, `can_save_ad`, `ui_states`, per-creative selection descriptors, and sanitized `unavailable_reasons` for desktop, iPhone, and Android clients.
- **TASK 18 (Admin Governance & Usage Stats)**: `MediaDownloadUsageStats` exposes `authorized_requests_granted` separately from `reported_client_completions` and `rejected_before_authorization` alongside delivery method, asset kind, provider, and reason breakdowns.

## 4. Verification Summary (Offline, PostgreSQL 17 Local)

All checks ran cleanly after the final code/test edits:

- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent` on `media_download.py`, `services/media/downloads`, and `tests/unit/test_ad_media_download.py`): `Success: no issues found in 8 source files`
- **Offline import / `create_app()` / Static DAG**: `TASK_04_4_STATIC_OK modules=210 cycles=0 api_routes=0 download_exports=13`
- **Full Pytest Suite** (isolated local PG17, offline sockets blocked): **`1003 passed, 1 warning in 121.73s`** (`0 skipped`; +21 new tests over 982 baseline, preserving pre-existing `StarletteDeprecationWarning`).
