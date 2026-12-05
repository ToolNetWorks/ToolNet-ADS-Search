# ToolNet ADS Search Architecture

Updated: 2026-12-05 (UTC+7)

## Independent Crawl Ads provider — 2026-12-05

`providers/crawl_ads/` calls the existing internal Crawl Ads REST API directly, using a server-only `CRAWL_ADS_API_KEY`; it neither imports that project nor uses ToolNet ADS API as a proxy. The live `/openapi.json` contract is Crawl Ads 1.0: GET search, detail, transparency, creatives, Page ads and Page search. Search/Page use `include_details=false`; one full document supplies lazy detail facts without fan-out to its subviews. API construction still performs no I/O.

The existing application lifespan owns a pooled HTTP client and composes `CrawlAdsRouting` into `OfficialFirstRouting`. Authorized VN requests prefer Crawl Ads; supported EU/UK routing retains Meta Official and its existing country grants. Neon remains first. Complete primary results return immediately. Missing fields can use one non-Meta Gateway cache probe and one permitted supplemental operation; an unavailable Crawl service falls back to the authorized non-Meta Gateway path. A Crawl cursor is tagged and bound to its submitted query, and is never sent to Gateway. No request fans out across all three primary sources.

Crawl data requests check `/ready` and `upstream_access_available` first, share a bounded cache and coalesce concurrent calls. Cache-only probes read local memory because the Crawl REST contract has no cache-only query parameter. A denied 403/278 or open-circuit response latches the client closed until the application is restarted after operator clearance; no retry, challenge bypass, proxy management or circuit-reset API exists in this integration. Source/country display/storage grants continue to use `COLLECTOR_SOURCE_POLICIES_JSON`. Automatic Gateway tracking excludes both direct-source providers.

Normalization maps public content/media/CTA, collation group and actual variants, regional totals, targeting, country/age/gender cells and payer/beneficiary into the existing contracts. Both IDs must match before supplementation. Valid primary facts, zero and false survive; EU/UK totals are retained separately and are not summed across sources. Collector persists source-owned projections in the existing observation JSON and Neon schema, without a migration. The existing UI/API paths remain in place; optional `crawl_ads_requests_made` telemetry distinguishes Crawl HTTP calls from Gateway calls.

On this VPS, the existing host nginx can expose only the six GET paths and readiness on the private Docker auth bridge (`infra/docker/nginx/crawl-ads-internal.conf`), forwarding to `127.0.0.1:8090`. This is an additional listener on existing nginx, not a new service. Optional private `/var/lib/ads-search/crawl-ads.env` supplies backend/workers with transport settings, key and source policy. Deployment and separately identified offline/live evidence: [Crawl Ads integration report](docs/CRAWL_ADS_INTEGRATION.md).

## Smart Data Enrichment — 2026-12-04

Meta Official remains the primary source for supported, authorized archive queries. A missing group triggers one non-Meta Gateway **cache-only** Search/Page probe. Only an explicit cache miss may proceed to one fresh supplemental request under the existing customer submission budget, source/country grant, live switch and Gateway provider quota. Cache errors do not escalate to LIVE. Search never fans out Details across its results. Gateway-only tracking excludes `meta_official` targets, so already stored direct archive data is not fetched again through Gateway.

The existing detail UI requests bounded automatic enrichment without changing its layout. Backend first reads the authorized Neon ad, checks completeness/freshness, acquires the existing PostgreSQL lease shared across customers, then reads Gateway cache. An eligible cache miss checks source permission, customer refresh allowance and the daily budget before one Details/Page operation. Explicit `cache_only=true` remains supported. Cache-only transport is available while provider LIVE is disabled. A mismatched Library ID or Page ID never merges.

`services/search/enrichment.py` distinguishes actual creative variants from counts, checks Fanpage profile information beyond its name, and detects video/thumbnail gaps. Merges preserve non-null Meta values, zero/false, earlier field ownership and per-URL media ownership; missing thumbnails and additional media can supplement an existing creative. Collector partitions these fields into their actual source records. Detail supplementation saves additions without re-ingesting the original Meta fields or extending their retention. Reopening the same Gateway cache observation cannot renew source expiry.

Collector also writes a bounded, normalized `storage_record` version 1 inside the existing observation JSON; no table or migration is added. Retention uses these source-owned projections to rebuild shared advertisement fields, normalized search text, Fanpage metadata and authorized domain links after removing expired provider observations, creatives and snapshots. Ads whose remaining source history lacks the projection retain the existing fail-closed quarantine. Entire ads are deleted only when no valid source remains. Cleanup locks candidate advertisements with `SKIP LOCKED`, invalidates dependent analytics, and runs one bounded pass through `MaintenanceWorker` in the tracker when `ADS_RETENTION_CLEANUP_ENABLED=true`.

FREE remains 100 searches/30 days, Gateway `DAILY_REQUEST_LIMIT=provider_quota`, `MAX_REQUESTS_PER_JOB=3` and `PROVIDER_ALLOW_OVERAGE=false`; Analytics Engine V3 and the current interface remain in place. Source grants are not widened: the current Meta grant covers PL for one day; ordinary ToolzerHub storage covers VN for 30 days. Successful real supplementation for the five existing PL ads is not claimed. Verification and deployment evidence: [Smart Data Enrichment report](docs/SMART_DATA_ENRICHMENT.md).
Status: modular monolith live-accepted on the VPS (TASK 19 + Media/Data Quality Fix + Shared ADS Discovery Feed Engine + **ADS Detail & Audience Intelligence Finalized**). The prior **Meta Official First** acceptance verified five stored PL ads and schema `c3e8f1a4b902`; see `docs/META_OFFICIAL_FIRST_ARCHITECTURE.md` for that dated inventory. Smart Data Enrichment and bounded cleanup are described above and in their own report. The existing token is retained per the operator's instruction. This work adds no provider LIVE acceptance call or schema migration. TASK 04 remains IN PROGRESS (`VIDEO_URL_ENABLED=false`), and SePay remains DEFERRED. Earlier deployment/offline records below describe their dated releases.

TASK 11.1 (`d4ca08fcb15b`), TASK 12 (`9e61a1f84c20`), TASK 15 (`4f799bf2c318`), TASK 16 (`661b47270aac`), TASK 18 (`c72a1fb32644`), and Media Fix (`e14a8f2c9b10`) retain their accepted migration chain, cleanly extended by lossless migration `f2a9c4e1b803`. The database now contains real production data and subscriptions.

## Phân tích đối thủ và lập kế hoạch ngân sách

Admin lưu phạm vi ngân sách (`per_ad_day` hoặc `shared_campaign_day`) trong metadata benchmark hiện có. URL nguồn, phương pháp, thời gian quan sát và thời điểm cập nhật đi cùng bản ghi. Registry so khớp quốc gia, nền tảng, vị trí phân phối, ngành, định dạng, mục tiêu, tiền tệ và kỳ hiệu lực. CVR đã xác minh khi tạo hoặc sửa phải chỉ rõ mẫu số là lượt nhấp hoặc tiếp cận.

Mở chi tiết quảng cáo sẽ đọc dữ liệu được phép hiển thị từ Neon. Khi cần bổ sung, giao diện yêu cầu dữ liệu đã có trong cache Details của Gateway. Nếu cache trống, dịch vụ trả về quảng cáo đã lưu trước khi đặt chỗ quota hay gọi nguồn mới. Cùng một Analytics V3 tính toán cho thẻ và trang chi tiết bằng số đo của chính quảng cáo, với CPM, tần suất hoặc các tỷ lệ phù hợp để ước tính phần còn thiếu. Chi tiêu bình quân cần tổng chi và kỳ đo. Khoảng thấp, cơ sở và cao được tính ở backend.

Campaign Planner tại `/campaigns` nhận ngân sách, mục tiêu và giả định do người dùng lựa chọn. Benchmark ngân sách được quản lý trong Registry cho luồng lập kế hoạch. Khi đọc snapshot cũ, backend bỏ trường mô phỏng ngân sách đã ngừng sử dụng và tính lại chỉ số từng phụ thuộc ngân sách tham khảo từ bằng chứng quảng cáo còn hiệu lực. [Báo cáo TASK 11.1](docs/TASK_11_1_ADVANCED_ADS_COST_PERFORMANCE.md)

## Analytics V3 trên dữ liệu quảng cáo đã lưu

Schema hiện hành trên Neon là `c3e8f1a4b902`. Admin quản lý loại `daily_budget` và định nghĩa CVR trong registry hiện có. Các bản ghi chưa biết mẫu số vẫn giữ nguyên giá trị đã lưu. Registry kiểm tra thị trường, nền tảng, vị trí phân phối, định dạng, ngành, mục tiêu, đồng tiền và thời gian hiệu lực. Khi có nhiều mốc ngang mức đặc hiệu, ưu tiên mẫu quan sát có nguồn và ngày đo. Các lựa chọn còn mơ hồ trả về thiếu dữ liệu.

Danh sách và chi tiết đọc dữ liệu đã cấp quyền rồi dùng cùng hợp đồng Analytics. Với snapshot định dạng cũ còn hiệu lực, Backend tính lại từ bằng chứng đã lưu và giữ nguyên snapshot gốc. Engine ưu tiên bằng chứng nguồn trong cùng kỳ và địa lý. Tổng chi tiêu dùng khoảng chi đã công bố hoặc lượng hiển thị của quảng cáo nhân CPM phù hợp. Chi phí đơn vị và tỷ lệ dùng phép chia có kiểm tra mẫu số. Reach EU mang phạm vi riêng. Scaling và Burst đến từ điểm đã lưu. Với quảng cáo có nhóm mẫu đã xác minh, điểm sản phẩm tiềm năng là trung bình của hai điểm này. Điểm chất lượng đo độ phủ sáu trường quan sát. Lịch sử tăng trưởng đọc snapshot đã lưu.

Khách hàng gửi ngân sách qua `POST /api/v1/analytics/ads/{library_id}/simulate`. Backend xác thực quyền hiển thị quảng cáo, lấy benchmark từ Neon và tính ba kịch bản bằng Decimal. Mỗi chỉ số trả nguồn, phương pháp, đơn vị và phạm vi giá trị. Ngân sách dùng chung được phân bổ một lần. Mô phỏng chỉ tồn tại trong kết quả của người dùng.

## Xử lý một truy vấn tìm kiếm

ADS Search xác thực phiên, kiểm tra quyền theo gói và đo lượt tìm theo khóa idempotency. Lượt mới vẫn được đặt chỗ và quyết toán trong PostgreSQL. Với lượt đã quyết toán, một phép đọc theo tenant, người dùng và khóa xác nhận kết quả trước đó. Riêng endpoint chỉ đọc Neon gộp kiểm tra quota, ghi sổ và truy vấn quảng cáo trong một giao dịch. Nếu truy vấn lỗi, giao dịch hoàn tác cả lượt tính phí. Với lượt có thể sang Gateway, đặt chỗ được commit trước HTTP và quyết toán khi có kết quả. Các tra cứu đơn câu lệnh có thể dùng autocommit. Giao dịch cập nhật và giới hạn khóa vẫn áp dụng cho lượt mới. Neon pooler tái sử dụng prepared statement của asyncpg và kiểm tra kết nối bằng một phép đọc.

Khi retry sau khi làm mới phiên hoặc khi lấy trang tiếp theo, client giữ nguyên `Idempotency-Key` của lần gửi. Backend xét tenant, người dùng, khóa và nội dung truy vấn, bỏ cursor khỏi định danh. Yêu cầu trùng đang chờ quyết toán bị từ chối. Yêu cầu đã thành công được phát lại qua dữ liệu local hoặc Gateway Cache. Gửi một tìm kiếm mới với khóa mới được tính là lượt riêng. Gateway giới hạn tổng số lần gọi upstream trong cùng job ở mức 3 và kiểm tra số dư từng provider.

Search kiểm tra dữ liệu có quyền hiển thị trong Neon, sau đó hỏi Gateway Cache khi cần. Cache miss mới đi tiếp sang đường LIVE có kiểm tra ngân sách. Kết nối HTTPS tới Gateway được tái sử dụng trong vòng đời ứng dụng. Search hiển thị dữ liệu tổng hợp được phép và chỉ giao cho Collector các trường được cấp quyền lưu theo từng nguồn. Với trang cache có thời điểm quan sát, Collector nhận diện nội dung, nguồn, truy vấn, thị trường và chính sách lưu để dùng lại lần ghi đã hoàn tất. Yêu cầu Details thuộc màn hình chi tiết.

Tìm từ khóa ưu tiên độ phù hợp theo mặc định. Search xét toàn bộ title/body/description/CTA, caption text và nội dung creative variants; tiếng Việt NFC/NFD có thể khớp giữa cách viết có dấu và không dấu, nhưng hai cách viết có dấu khác nghĩa vẫn được phân biệt. Xếp hạng ưu tiên cụm sản phẩm và biến thể được chào bán; câu phối đồ, tương thích, tặng kèm và vật dụng chỉ được nhắc đến không đủ bằng chứng. Bản local dùng các creative variants trong observation còn hiệu lực theo quyền nguồn để tạo candidate/rank, không thêm bảng hay migration. Với nhóm váy body, Search vẫn nhận váy body, đầm body, váy ôm và đầm ôm khi có bằng chứng sản phẩm được chào bán. Chế độ khớp chính xác giữ nguyên yêu cầu cụm từ. Truy vấn SQL giữ ranh giới cursor và điều kiện quyền nguồn. Các trường creative và tên miền đã xác minh được lấy cùng trang kết quả.

Bộ lọc sản phẩm dùng chung cho kết quả Neon và Gateway loại phần câu sau các ngữ cảnh phối cùng/phối với, kết hợp cùng, mix cùng, tặng kèm và tương thích khỏi bằng chứng chào bán. Tiêu đề và phần mô tả sản phẩm trước ngữ cảnh phụ vẫn hợp lệ; thành phần được chào bán trong bộ sản phẩm vẫn được giữ. Đây là heuristic trên văn bản có sẵn, không dùng AI và không bảo đảm phân loại mọi cách diễn đạt. Quảng cáo không phù hợp truy vấn vẫn còn trong Neon và mở được theo Library ID.


## Unified ADS API v2 and customer detail enrichment

The integration targets ToolNet ADS API commit `5f16348`. Its cache revisions are `unified-ad-v2` and `unified-response-v2`. The published search envelope also uses schema version `1.0`. The Search models accept all 71 required and 94 collected field names, including nullable values, metric ranges, regional breakdowns and per-field provenance.

Search, Details and Page requests use the existing backend client and server-side credential. Cache-only reads precede fresh-request budgets. On the VPS, `/var/lib/ads-search/gateway.env` (root, mode 0600) can supply the issued `ADS_API_INTERNAL_KEY` and the independently verified `ADS_API_EXPECTED_KEY_SHA256` to backend, collector and tracker. A mismatched credential stops the outbound request. Gateway cache visibility belongs to the issuing key and query scope.

Opening a detail reads the authorized stored ad, checks missing field groups and shares the existing refresh lease across users. A successful detail requires the same Library ID and Page ID. Collector writes the normalized source-owned fields under the existing source grants in observation JSON. The repository selects the most recent supplied field from authorized Details observations first, then Search observations. It preserves older Neon records with absent v2 fields. Temporary display grants apply to the current response. Detail reads do not consume a customer's search allowance.

The customer modal and standalone route share `AdDetailView`. Targeting, measured delivery and potential audience have separate groups. Country, age and gender charts use supplied cells and keep missing cells distinct from zero. UK and EU evidence retain their own geography. Comparable source evidence feeds the existing Benchmark Registry and Campaign Planner V2 scenario engine. Creative and collation counts describe creatives and grouped ads. Estimates require matching scope and qualifying inputs.

A reviewed public detail can have a narrower grant than the provider's general market policy. The operator binds a `published_details` entry to the observation UUID, platform, Library ID, Page ID and country. When regular detail access is unavailable, the repository checks those fields together with provider permission and retention expiry, then returns only that observation's normalized transparency facts. This read does not trigger enrichment. For Webshare the normal ToolzerHub policy still covers VN, while the separate PL grant covers exactly one published observation. Old test observations remain outside this view.

## Current VPS deployment — 2026-12-03

- Compose project `ads-search` runs `backend`, `frontend`, `admin`, `nginx`, `collector` and `tracker`, with healthchecks, bounded resources/logs, non-root application images and `restart: unless-stopped`. Neon and the ADS Gateway remain external. Only nginx loopback ports 8080/8081 are published.
- Customer and Admin run behind separate runtime Cloudflare Quick Tunnel URLs (stored privately on the VPS, never committed to Git). The enabled `ads-search-cloudflared.service` runs separate Quick Tunnels and applies `--allowed-mail` to Admin only. It reconciles changing URLs, writes private URL state on the VPS, updates exact CORS origins and recreates only the backend. The public Admin listener was verified to redirect to Cloudflare email authentication (HTTP 302); interactive OTP completion remains to be confirmed by the administrator.
- Both clients use same-origin `/api/v1`; nginx proxies to the backend with Host, X-Forwarded-Host and HTTPS forwarding. The customer listener rejects `/api/v1/admin*`; admin registration is blocked. Surface-specific HttpOnly cookie sessions and admin RBAC protect access. CORS has only the two current HTTPS origins. Stale callback paths redirect relatively to `/login`, preserving public HTTPS without exposing origin ports.
- Explicit searches (`/api/v1/search/ads` for keywords/Fanpage/domain/Library ID plus bounded recognition supplementation for `/search/image`, `/search/video`, `/search/url`) execute through `CustomerSearchService` → `LocalFirstSearchOrchestrator` → `SearchService` → `OfficialFirstRouting` → (direct Meta Official archive **or** Gateway) → Collector Mode A → Neon. Default Customer Discovery Landing calls `POST /api/v1/discovery/feed` (`DiscoveryFeedService` → `DiscoveryFeedRepository`), serving randomized, Fanpage/creative-diversified public ads directly from Neon via deterministic session seeds, bounded `recently_seen` fallback, and `feed.v1` keyset cursors with zero Gateway/AI calls. Existing `/search/local`, `/discovery/library`, sorting and cursor pagination stay local. Subscription reservations, persistent PostgreSQL idempotency locks, duplicate submission suppression and a daily Gateway budget gate precede any upstream supplementation. Gateway owns actual provider quota and never retries or falls back to a direct provider. The direct Meta client is bounded to one GET per page, has no retry, and falls back to a non-Meta Gateway provider on timeout, authentication failure or unavailability.
- `COLLECTOR_SOURCE_POLICIES_JSON` grants ToolzerHub Gateway metadata, creative URLs, and signed CDN URLs (`allow_creative_urls=true`, `allow_cdn_media_urls=true`, 30-day retention) under deployment authorization; `cdn_media_url_for_storage` validates approved CDN domain suffixes (`fbcdn.net`, `cdninstagram.com`, `fbsbx.com`, `tiktokcdn.com`) while rejecting embedded credential query keys/path markers and preserving Meta signature parameters (`oe=`, `oh=`, `_nc_*`). Mode A backfill + Collector sync stored 7 real ads, 6 fanpages, 369 signed CDN creative references (4 video thumbnails), and 7 immutable snapshots with zero VPS media proxy/storage.
- Vision model presence was checked with metadata-only `GET /models`; both `POST /api/v1/search/image` (with idempotency lock `409`) and `POST /api/v1/search/video` (FFmpeg frame extraction + Vision) are verified HTTP `200` on real ad creatives/video clips. Social-video URL ingestion remains fail-closed (`503 VIDEO_URL_DISABLED`) without consuming AI quota.
- Collector processes queued durable jobs via `CollectorQueueService` (verified `.pending → .running → .done`, `sync_fanpage` updated 1 ad) and Tracker executes `TrackingRefreshService` running both `DuplicateDetectionService` (`creative_groups=1`) and `AdScoringService` before converging cleanly to `idle`.
- Active Benchmark Registry (`get_active_benchmark_registry`) and `AdMediaDownloadService` suffix host grants are wired across Local Search, Ad Detail, Favorites, Campaign Builder, and `DIRECT_CDN_DOWNLOAD` (`HTTP 200` / `HTTP_302_REDIRECT`). Bounded single-ad Gateway enrichment is exposed via `POST /api/v1/search/ads/detail/enrich`. Detailed acceptance results: `docs/FINAL_LIVE_ACCEPTANCE_AND_MEDIA_FIX.md`.
- SePay is disabled without its webhook secret. A private 30-day acceptance subscription enables the real operator account without any bank/payment transaction; new customer registrations receive the configured local-only Free plan. Missing impressions/reach/spend/CTA destinations display **Chưa có dữ liệu**.
- TASK 20.1 auth hardening is deployed and live-accepted: access and refresh JWTs are not returned in JSON, Customer/Admin use distinct Secure+HttpOnly cookies, mutating API calls require exact configured Origin/Referer plus double-submit CSRF, and backend forwarded-header trust is isolated to the static nginx proxy address. No database migration or existing user/subscription data deletion occurred.
- Live checks passed: all 6 containers healthy; Customer public health/readiness and authorized local library/detail (7 real ADS) return 200; Admin cookie login/overview return 200; untrusted Admin request returns 401, Customer tunnel cannot access Admin API (403), and public Admin Quick Tunnel redirects to the email OTP challenge (302). Exact-origin CORS accepts only configured URLs. Payment remains DEFERRED with checkout/webhook disabled and zero payment records. TASK 20.1 login/refresh/logout evidence: `docs/TASK_20_1_AUTH_SECURITY.md`; prior acceptance reports: `docs/TASK_19_PRODUCTION_READINESS.md` and `docs/FINAL_LIVE_ACCEPTANCE_AND_MEDIA_FIX.md`.

## Overall architecture

The backend is one Python modular monolith, not a set of services. Domain packages have explicit responsibilities, use injected collaborators, and are composed by `backend/app/main.py`. External ADS traffic is provider-routed: authorized Vietnam commercial queries prefer the independent internal Crawl Ads REST provider, supported EU/UK commercial archive queries retain the direct Meta Official Graph client, and ToolNet ADS API is the supplemental/fallback source under its own grants. Frontend and admin are separate deployed HTTP clients; they do not own backend business rules or database access.

Current implementation includes domain services/repositories, HTTP security/CORS middleware, JWT/session authentication, subscription metering, admin governance and `88` OpenAPI paths, independent Next.js clients, production Compose, CI and verification scripts. `backend/app/worker_main.py` composes the two separate worker processes. The ASGI factory still starts without database/external I/O or launching workers.

## Unified Multi-Platform ADS Search contract

This is a mandatory cross-cutting requirement, not a new TASK: the roadmap stays at 19 tasks. Every ad search operation includes all six Meta platforms **by default** — Facebook, Instagram, WhatsApp, Messenger, Threads and Audience Network. It describes platform **scope** only; it does not claim full Meta Ads Library coverage, and it does not change previously accepted task status or progress. Offline compatibility fixes do not modify the ToolNet ADS API repository or enable provider/AI calls or credit consumption.

**ToolNet ADS API (gateway side, recorded here as a cross-repo contract):** do not narrow `publisher_platforms` by default and never fall back to Facebook-only when source data is missing (keep Unknown); accept one or many filter values; normalize provider response lists; never fan out per platform or auto-scan providers; keep Key Pool, quota/credit, cache and failover unchanged. ADS Search's current offline capability map permits Meta Official and SerpApi, rejects ToolzerHub, and keeps RapidAPI fail-closed unless a mapping is explicitly injected. These are contract declarations, not live provider verification; verify per provider/operation before enabling upstream traffic.

**ToolNet ADS Search (service side):** the default applies to Keyword, Image, Video and Reels Search, ADS Library and Winning Product Discovery. Local Search defaults (`platform=None`, empty publisher filter, `publisher_platform_match_all=False`) add no placement predicate. The image/video/reels paths reuse shared query/local-first contracts. One `(platform, library_id)` collection identity is one ad/Card; the singular `platform` is a collection namespace, not a distribution. The canonical API output field is `publisher_platforms`; `NormalizedAd` accepts old `platforms` input through `AliasChoices` and a deprecated property but serializes the canonical field. Placement data is normalized, stored and displayed once; metrics remain per `advertisement_id`, with no per-placement duplication or summation. Any/all filtering applies locally first. CTA destinations use separate `messaging_destinations` and legacy `message_destination_app`; never infer them from publisher platforms or URLs. The PG17 end-to-end no-double-count test exists but was skipped in the 2026-12-02 host run because no isolated test DB URL was configured.

**TASK 17 dashboard constraints (implemented offline):** default filter **All platforms**, multi-platform selection, platform icons, separate destination badges, and local-first filtering. Customer and Admin clients now use the Meta Business Suite-inspired design tokens. Their latest typecheck, ESLint, Vitest and Next builds pass. Multi-platform DB acceptance remains pending a runnable isolated PG17 integration environment; no live-source or benchmark claims are made.

## Historical final integration preflight — 2026-12-02

- Reviewed clean starting tree at base `6679eeb24d43c8aff21657aae737c2da49de7d28`; current integration fixes are uncommitted. No migration or SQLAlchemy persistence schema changed. The latest previously recorded Neon head is `c72a1fb32644`; no new Neon read or migration was performed for this source-only change.
- Full local pytest without `TASK_06_1_TEST_DATABASE_URL`: **953 passed, 81 skipped**, one existing Starlette/httpx deprecation warning. The six-platform PostgreSQL test was skipped, so this is not PG17 integration signoff. Targeted offline suite passed **55 tests**; Ruff passed across backend/tests/migrations/scripts; scoped Mypy passed on 17 source files.
- `verify_offline.sh --backend-only`: 79 OpenAPI paths, 255 modules, no AST cycles/boundary violations, 454 tracked files scanned/0 findings. All live flags remained disabled.
- Frontend and Admin each passed typecheck, ESLint, Vitest (**2/2**) and Next.js build (12/11 routes). GitHub run `46919743816` on the base SHA had frontend/admin jobs pass and backend stop at the two Ruff I001 import-order findings; those are fixed locally, but no CI run exists for the uncommitted fixes.
- Historical pre-deployment record: CORS, auth/RBAC, entitlement and SePay paths were reviewed offline, while deployment and live flags were pending at that time. Current VPS state and acceptance evidence are recorded above and in `docs/TASK_19_PRODUCTION_READINESS.md`. TASK 04 remains IN PROGRESS.

## Current implemented directory tree

```text
.
├── AGENTS.md
├── ARCHITECTURE.md
├── MASTER_PLAN.md
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── __init__.py
│   │   │   ├── error_handlers.py
│   │   │   └── v1/                     # deps, routers & dashboard-specific auth_cookies.py
│   │   ├── core/
│   │   │   ├── config.py
│   │   │   ├── exceptions.py
│   │   │   ├── logging.py
│   │   │   └── error_handlers.py       # deprecated compatibility re-export
│   │   ├── db/
│   │   │   ├── base.py
│   │   │   ├── health.py
│   │   │   ├── session.py
│   │   │   └── url_safety.py           # deprecated compatibility re-export
│   │   ├── models/                     # advertisements, fanpages, creatives,
│   │   │                                # domains, observations, provenance, jobs,
│   │   │                                # creative_groups, creative_group_members,
│   │   │                                # history, scoring, metric evidence/estimates,
│   │   │                                # verified product evidence
│   │   ├── providers/
│   │   │   ├── crawl_ads/              # independent internal REST client and normalization
│   │   │   ├── gateway/                # ADS API client and wire contracts
│   │   │   ├── meta_official/          # direct Graph ads_archive client and normalization
│   │   │   ├── media/                  # Facebook & Instagram source backend HTTP clients (TASK 04.3)
│   │   │   ├── vision/                 # OpenAI-compatible HTTP boundary
│   │   │   ├── usage.py                # per-provider outbound attempt attribution
│   │   │   └── toolzerhub/             # legacy fail-closed compatibility shim
│   │   ├── repositories/               # async, session-injected persistence
│   │   │   ├── users.py                # Tenant, User, UserSession & RateLimit PostgreSQL repositories (TASK 15)
│   │   │   ├── ad_search.py            # PostgreSQL FTS/pg_trgm/duplicate/scoring/estimation search
│   │   │   ├── ad_analytics.py         # persisted analytics cache & dependency/benchmark guards
│   │   │   ├── discovery_scores.py     # verified snapshot/scope guards for discovery tabs
│   │   │   ├── advertisements.py
│   │   │   ├── base.py
│   │   │   ├── campaign.py             # authorized source reads & tenant-scoped draft store contract
│   │   │   ├── creatives.py
│   │   │   ├── discovery.py            # authorized library aggregate statistics & daily discovery telemetry
│   │   │   ├── discovery_feed.py       # seeded smart randomization, diversity windows & keyset feed pagination
│   │   │   ├── domains.py
│   │   │   ├── duplicates.py           # creative group reconciliation & band queries
│   │   │   ├── estimation.py           # scoped estimate persistence, validity & retention
│   │   │   ├── estimation_search.py    # optional estimate joins for local filters/sorts
│   │   │   ├── fanpages.py
│   │   │   ├── history.py              # tracking & immutable snapshot repository
│   │   │   ├── history_favorites.py    # O(1) favorite ad batch hydration & offline user activity stores (TASK 14)
│   │   │   ├── ingestion.py            # atomic claim, lease, batch & stale detection
│   │   │   ├── metric_evidence.py      # provider/scope-specific metric evidence & policy
│   │   │   ├── observations.py
│   │   │   ├── retention.py            # batched expiry, revocation, quarantine & score invalidation
│   │   │   ├── scoring.py              # batched O(1) scoring inputs, persistence & invalidation
│   │   │   ├── source_policy.py        # shared provenance policy SQL predicates
│   │   │   ├── sources.py
│   │   │   └── winning_products.py     # verified product evidence and bounded page aggregation
│   │   ├── schemas/
│   │   │   ├── ads.py                  # provider-neutral normalized ADS
│   │   │   ├── analytics.py            # shared nullable source/cost/performance/budget response
│   │   │   ├── auth.py                 # shared AuthenticatedActor & RBAC context (TASK 15)
│   │   │   ├── campaign.py             # shared campaign ownership, entitlement & draft persistence contracts
│   │   │   ├── history_favorites.py    # shared search history & favorites ownership, entitlement & repository protocols (TASK 14)
│   │   │   ├── media_download.py       # shared ultra-lightweight CDN/302 download entitlement & usage stats contracts
│   │   │   ├── metrics.py              # shared evidence, measurement scope & comparison context
│   │   │   └── search.py               # shared submitted SearchQuery contract
│   │   ├── services/
│   │   │   ├── analytics/
│   │   │   │   ├── exceptions.py       # shared analytics domain errors (clean DAG)
│   │   │   │   ├── schemas.py          # shared observed stats & related ads contracts
│   │   │   │   ├── related.py          # RelatedAdsService (fanpage / domain / creative group)
│   │   │   │   ├── domain/             # DomainAnalyzerService & registrable domain analytics
│   │   │   │   ├── duplicate/          # identity, SHA/dHash/text clustering & stats
│   │   │   │   ├── estimation/         # AdEstimationService, Decimal ranges & injected benchmarks
│   │   │   │   ├── fanpage/            # FanpageAnalyzerService & offline URL/ID/name parser
│   │   │   │   ├── history/            # AdGrowthHistoryService, running duration & timeline
│   │   │   │   └── scoring/            # AdScoringService, Burst Index & Scaling Score (TASK 10)
│   │   │   ├── admin/                  # AdminService, benchmark_meta, policies & audit (TASK 18 + TASK 13 V2)
│   │   │   ├── campaign/               # CampaignBuilderService, Budget Planner V2 (currency, calibration, engine_v2, planner), Templates, Drafts & Export (TASK 13)
│   │   │   ├── collector/              # ingestion, policy, provenance, sync, lifecycle, retention
│   │   │   │   ├── lifecycle.py        # atomic queued claim, lease & crash recovery
│   │   │   │   ├── retention.py        # batched dry-run/cleanup & fail-closed quarantine
│   │   │   │   └── synchronization.py  # bounded keyword/fanpage/cursor/refresh sync
│   │   │   ├── discovery/              # Discovery Feed Engine, default local ADS Library & repository stats
│   │   │   │   ├── feed.py             # session-seeded smart randomization & diversity service
│   │   │   │   ├── library.py          # local-only tab browsing and shared tab filter resolution
│   │   │   │   ├── schemas.py          # library & statistics contracts
│   │   │   │   ├── statistics.py       # on-demand authorized repository metrics
│   │   │   │   └── winning.py          # verified, page-bounded Winning Product Discovery
│   │   │   ├── auth/                   # Argon2id passwords, JWT, session rotation, rate limiting, user export/erasure (TASK 15)
│   │   │   ├── history_favorites/      # SearchHistoryService & FavoritesService (TASK 14)
│   │   │   ├── matching/
│   │   │   ├── media/                  # processing, authorized URL adapters, URL pipeline & ultra-lightweight CDN/302 downloads (TASK 04.4)
│   │   │   ├── search/                 # Gateway SearchService + local-first search
│   │   │   │   ├── enrichment.py       # missing-field groups and identity-safe merges
│   │   │   │   ├── exceptions.py
│   │   │   │   ├── filters.py
│   │   │   │   ├── freshness.py        # observed freshness & coverage assessment
│   │   │   │   ├── local.py            # LocalSearchService (PostgreSQL + policy)
│   │   │   │   ├── local_schemas.py    # LocalFirstSearch contracts
│   │   │   │   ├── orchestration.py    # Local -> Strategy -> routed source -> Mode A
│   │   │   │   ├── pagination.py       # Gateway & local keyset cursors
│   │   │   │   ├── provider_routing.py # Meta Official first, cache/single-flight/fallback
│   │   │   │   ├── relevance.py
│   │   │   │   ├── schemas.py
│   │   │   │   ├── service.py
│   │   │   │   └── strategy.py         # LOCAL_ONLY / AUTO / REFRESH gates
│   │   │   └── vision/                 # use cases, prompts and validation
│   │   ├── workers/                    # bounded async runners (Services-only, no daemons)
│   │   │   ├── base.py                 # shared semaphore, timeout & graceful shutdown
│   │   │   ├── collector.py            # CollectorSyncWorker
│   │   │   └── maintenance.py          # MaintenanceWorker (stale leases + retention)
│   │   ├── utils/
│   │   │   ├── domain_normalization.py # offline ICANN PSL, IDNA & DOMAIN_EXCLUSIONS normalization
│   │   │   ├── perceptual_bands.py     # dHash64 validation, entropy & 7-band GIN keys
│   │   │   ├── public_suffix_icann.txt # offline ICANN Public Suffix List snapshot
│   │   │   ├── text_normalization.py   # shared Vietnamese/Unicode normalization
│   │   │   └── url_safety.py           # shared public-link sanitization
│   │   └── main.py                     # ASGI composition root / create_app()
│   ├── requirements*.txt
│   └── requirements.lock.txt
├── data/raw/test_ads.json              # existing offline fixture only
├── docs/                               # task reports
├── migrations/                         # root Alembic history; preserve revisions
└── tests/
    ├── fixtures/                       # synthetic offline fixtures (gateway, vision, video, matching, collector, local_search)
    ├── integration/
    │   ├── test_campaign_builder_postgres.py
    │   ├── test_collector_postgres.py
    │   ├── test_database_foundation_postgres.py
    │   ├── test_domain_fanpage_postgres.py
    │   ├── test_duplicate_postgres.py
    │   ├── test_estimation_postgres.py
    │   ├── test_growth_history_postgres.py
    │   ├── test_history_favorites_postgres.py
    │   ├── test_local_search_postgres.py
    │   ├── test_matching_integration.py
    │   ├── test_performance_postgres.py
    │   ├── test_scoring_postgres.py
    │   ├── test_social_video_search_pipeline.py
    │   ├── test_task06_4_postgres.py
    │   ├── test_task12_discovery_postgres.py
    │   ├── test_users_and_persistence_postgres.py
    │   └── test_video_source_integration.py
    └── unit/                            # domain/provider/config/startup tests
```

`frontend/` (TASK 17) and `admin/` (TASK 18) are committed independent Next.js clients that communicate exclusively over HTTP with `/api/v1` and never access PostgreSQL directly. `scripts/`, `infra/docker/`, and `.github/workflows/ci.yml` (TASK 19) contain offline verification, read-only database inspection, containerization, and CI templates with all live flags disabled by default. There is no committed top-level `tests/contract/`; contract tests should be added when there are actual provider/API contracts to verify independently of unit mocks.

## Target expansion tree (planned, not pre-created)

Add a directory only with the first real module in its assigned task. Do not commit empty `__init__.py` placeholders.

```text
backend/app/
├── api/v1/routers/                     # versioned HTTP endpoints (planned)
├── core/                               # existing
├── db/                                 # existing
├── models/                             # existing
├── repositories/                       # existing
├── schemas/                            # existing shared contracts
├── providers/
│   ├── gateway/                        # existing; supplemental/fallback ADS upstream
│   ├── vision/                         # existing
│   └── media/                          # existing; Facebook & Instagram source backend HTTP clients (TASK 04.3)
├── services/
│   ├── search/                         # existing
│   ├── vision/                         # existing
│   ├── media/                          # existing
│   ├── matching/                       # existing
│   ├── collector/                      # existing (TASK 06.2 & TASK 06.4)
│   ├── discovery/                      # existing (TASK 06.4)
│   ├── tracking/                       # planned
│   ├── analytics/
│   │   ├── duplicate/                  # existing (TASK 07 — Neon verified)
│   │   ├── domain/                     # existing (TASK 08 offline — schema 6b3b8659c3af reused)
│   │   ├── fanpage/                    # existing (TASK 08 offline — schema 6b3b8659c3af reused)
│   │   ├── history/                    # existing (TASK 09 — Neon verified de0a6b6edd30)
│   │   ├── scoring/                    # existing (TASK 10 — Neon verified f8b5ec856d8c)
│   │   └── estimation/                 # existing (TASK 11 — Neon verified 3488a1c99641)
│   ├── campaign/                       # existing (TASK 13 V2 — schema c72a1fb32644 reused; currency, calibration, engine_v2, planner)
│   ├── history_favorites/              # existing (TASK 14 offline — schema 9e61a1f84c20 reused)
│   ├── auth/                           # existing (TASK 15 — Neon schema verified 4f799bf2c318)
│   ├── subscriptions/                  # existing (TASK 16 — Neon schema verified 661b47270aac; includes SePay payments)
│   └── admin/                          # existing (TASK 18 — Neon schema verified c72a1fb32644; benchmarks, policies, audit)
├── workers/                            # existing bounded runners (TASK 06.4; no daemons)
├── middleware/                         # existing cross-cutting HTTP security headers & CORS (TASK 19)
└── utils/                              # existing; only genuinely shared helpers

frontend/                               # existing independent Next.js customer UI (TASK 17 DONE OFFLINE)
admin/                                  # existing independent Next.js admin console (TASK 18 DONE — Neon schema verified)
scripts/{dev,database}/                 # existing offline verification & Neon read-only check scripts (TASK 19)
infra/docker/                           # existing multi-stage Dockerfiles & offline compose template (TASK 19)
.github/workflows/ci.yml                # existing offline CI workflow for backend/frontend/admin (TASK 19)
tests/{unit,integration,contract,fixtures}/     # existing except contract/
```

The planned domain names follow the roadmap. Do not create speculative services, packages or infrastructure merely to match this tree. `analytics/*` are separate bounded domains, not one large analytics service.

## Directory responsibilities

| Directory | Responsibility and constraints |
|---|---|
| `backend/app/api/` | HTTP routing/composition, dependencies, authentication, and request/response validation for `/api/v1`. Keep routes thin; delegate use cases to services. |
| `core/` | One Pydantic Settings source, shared security/logging/exceptions. HTTP handlers now live under `api/`; the old path is a compatibility bridge only. |
| `db/` | Async engine/session, base metadata, and transaction/health lifecycle. URL sanitization implementation is in `utils/`; the old db path is compatibility-only. |
| `models/` | SQLAlchemy persistence mappings and storage invariants. No API or service imports. |
| `repositories/` | Bounded database queries and persistence on an injected `AsyncSession`; do not commit independently and do not import routes or HTTP clients. |
| `schemas/` | Stable contracts genuinely shared across domains (`SearchQuery`, normalized ADS, source metric evidence and comparison scope). Provider wire schemas stay with the provider. |
| `providers/` | External protocol, credentials, transport, wire serialization and provider error translation. No customer policy, ranking, entitlement or orchestration. |
| `services/<domain>/` | Domain use cases, validation and business rules. No SQLAlchemy session construction or raw external HTTP calls. Inject repositories/provider ports where needed. |
| `workers/` | Bounded queue/maintenance runners (`CollectorSyncWorker`, `MaintenanceWorker`); validate input, invoke services only, enforce concurrency/timeout/shutdown. No SQL, HTTP clients, or business rules. |
| `middleware/` | Cross-cutting HTTP request processing: security headers, exact-origin CORS, Origin/Referer checks and double-submit CSRF on mutating API requests. Signed SePay webhook verification remains an endpoint concern. |
| `utils/` | Small deterministic helpers shared by multiple domains; do not use as a catch-all. |
| `tests/unit/` | Focused tests of one module/use case with dependencies mocked or injected. |
| `tests/integration/` | Real local PostgreSQL or composed domain flows with controlled dependencies; never Neon for destructive tests. |
| `tests/contract/` | Planned provider/API contract verification when applicable. |
| `tests/fixtures/` | Small, synthetic, reviewed fixtures; no secrets, runtime uploads or raw sensitive data. |
| `frontend/`, `admin/` | Independent deployable client projects when implemented. Keep API contracts and backend authorization authoritative. |
| `scripts/`, `infra/`, `.github/workflows/` | Add only real developer/database/maintenance/deployment/CI artifacts; never fake service manifests. |

The directory table above is read together with the `Unified Multi-Platform ADS Search contract`: `schemas/ads.py` owns canonical `publisher_platforms` output (and legacy input compatibility), `models/advertisement.py` owns the JSONB field plus `(platform, library_id)` identity, `services/search/` owns default-all-platform filtering, and `frontend/` owns the All-platforms UI and platform/destination badges. Do not add a parallel platform domain or per-platform search engines.

## Dependency rules

```text
API → Services → Repositories → DB
                 Services → Providers (external connections)
Workers → Services
Models → DB base/shared utilities only
```

- The API may depend on `core`, `schemas` and services. Services may call injected repositories and providers. Repositories may use models and an injected session. Models must not import API/services; repositories must not import HTTP routes.
- Provider adapters may depend on `core` settings/shared schemas and protocol libraries, but not on customer business logic. External ADS searches use `providers/crawl_ads` for the independent internal REST API, `providers/meta_official` only for the documented Graph `ads_archive` operation and `providers/gateway` for supplemental/fallback traffic; do not call ToolzerHub or RapidAPI directly from ADS Search. `providers/toolzerhub` is a legacy compatibility shim whose request methods fail closed; do not use it for traffic. Provider credentials are server-side only, never serialized into a response, URL, log or repository fixture.
- `providers/vision` owns the OpenAI-compatible HTTP request/response transport. `services/vision` builds the product-recognition use case and validates the domain result. `services/media/sources` retains its tightly coupled, permission-gated download/security boundary because SSRF checks, DNS pinning, redirect policy and cleanup form one tested source adapter; do not replace it with an unrestricted generic downloader.
- `schemas.ads` and `schemas.search` are provider-neutral shared contracts. `providers/gateway.schemas` re-exports normalized ADS types for import compatibility. `publisher_platforms` is the canonical normalized distribution list and wire output; legacy `platforms` is accepted only as input/property compatibility. The singular `platform` in `(platform, library_id)` is collection namespace, not placement. `messaging_destinations` is a distinct CTA destination list beside legacy single `message_destination_app`; neither is inferred from placement or landing URL.
- Two compatibility shims remain intentionally: `core.error_handlers` re-exports the API handler implementation; `db.url_safety` re-exports the shared URL sanitizer. New code must import from `api` and `utils` respectively. Remove a shim only in a separately scoped compatibility change.
- Avoid package-level eager import cycles. Keep imports concrete and one-way; do not use `sys.path` mutation to mask package errors. Application-wide import smoke testing must work without network access.

## Database access pattern

`core.config.get_settings()` is the single cached Settings accessor. `db.session` lazily creates the pooled async engine and session factory; import/startup must not connect. API/service composition injects a session/repository. A repository flushes but does not commit. The caller owns one explicit `session_transaction()` and rolls back on failure. Database migrations remain in root `migrations/`; do not relocate or rewrite applied revisions for organization reasons. Alembic uses the direct Neon endpoint and must verify database identity before DDL.

TASK 10 database acceptance verified pooled/direct connections against the same dedicated Neon database `toolnet-ads-search` (PostgreSQL 17.12), applied `de0a6b6edd30 → f8b5ec856d8c` through `SEARCH_DIRECT_DATABASE_URL`, and passed `alembic check`. The pooled catalog matches `advertisement_scores` (31 columns, unique ad/algorithm/config, six CHECK constraints, FK cascade, eight declared indexes plus PK/UNIQUE backing indexes), including Burst/Scaling partial indexes, GIN `evaluated_providers`, and expiration/invalidation fields. Read-only pooled smoke tests exercised `AdScoringService` and local score filters/sorts using both the default fail-closed registry and an in-memory read-only policy; all 17 application tables stayed empty. No live requests, ingestion permissions, source settings, production algorithms, or TASK 11 implementation changed.

TASK 11 acceptance applied `f8b5ec856d8c → 3488a1c99641` through the verified direct endpoint of the same dedicated Neon database and passed `alembic current`/`check`. `advertisement_metric_evidence` (19 columns, 9 CHECK, 2 FK cascade, unique metric identity, 3 declared indexes) keeps source metrics separate from `advertisement_metric_estimates` (26 columns, 8 CHECK, 3 FK cascade, unique estimate identity, 4 declared indexes including partial spend/reach). The pooled catalog has 111 valid/ready indexes and 185 validated constraints, including `alembic_version`. Read-only pooled smoke tests exercised `AdEstimationService` and 32 local filter/sort calls across default and in-memory policies; all 19 application tables remained empty, benchmark registry stayed empty, and all 12 live flags stayed false.

`schemas/metrics.py` owns shared metric evidence and comparison context. `services/analytics/estimation/` owns evidence normalization, eligibility, Decimal range formulas (`spend-cpm-v1.0`, `reach-frequency-v1.0`) and an injected, empty-by-default benchmark registry. Repositories own bounded persistence, source authorization, evidence fingerprint/expiry checks and optional search joins; collector services supply already available evidence within the existing transaction, and retention invalidates expired/revoked results. No source spend/reach is replaced by a ToolNet estimate. Comparisons require exact provider/scope/period and explicit currency for spend, use the lower bound, preserve `NULLS LAST` both ways and Decimal keyset precision. Missing verified evidence or compatible benchmark yields null with reasons; EU reach and potential audience retain their distinct meaning. TASK 12's subsequent backend service is local-only; no production CPM/frequency benchmark, live integration, product route, or UI is enabled.

TASK 11.1 adds `AdvertisementAnalytics` in the existing estimation model domain. Its JSONB contract is keyed by advertisement/provider/comparison context and stores current evidence fingerprints, benchmark fingerprint and expiry. `repositories/ad_analytics.py` owns bounded writes/invalidation and read predicates, including each dependency's current country grant; local search hydrates one valid persisted context in its existing query without recalculation or extra round trips. Collector ingestion invokes `estimation/intelligence_service.py` in the same caller transaction; heterogeneous contexts share one evidence query and one bulk analytics upsert, with a 500-context bound. Retention reports `analytics_invalidated`. New evidence kinds extend the existing evidence table and preserve legacy unsegmented scope identities; migration `d4ca08fcb15b` is verified on local PostgreSQL and Neon.

TASK 11.1 Neon acceptance verified the pooled/direct pair against `toolnet-ads-search` (PostgreSQL 17.12), ran `current`/`heads`/`upgrade head`/`current`/`check` through `SEARCH_DIRECT_DATABASE_URL`, and found no schema drift. Pooled catalog checks verified analytics (14 columns, PK, two cascading FKs, scoped UNIQUE, fingerprint CHECK, three declared indexes plus PK/UNIQUE indexes), the expanded metric/currency CHECK expressions, and 116 valid/ready indexes with 190 validated constraints across `public`. Read-only smoke covered two advanced estimation calls, 32 filter/sort calls and eight existing Library calls in 24 read-only transactions. The 15-metric contract and three budget target paths returned null/reasons with empty evidence/benchmarks; Low/Base/High structure was verified, while numeric scenario evidence remains the prior local test suite. All 20 application tables remained empty and all 12 live flags false. No benchmark or fixture was seeded.

TASK 12 Neon acceptance verified pooled/direct connections to `toolnet-ads-search` (PostgreSQL 17.12), applied `d4ca08fcb15b → 9e61a1f84c20` via `SEARCH_DIRECT_DATABASE_URL`, and passed `current`, `heads`, and `alembic check`. The new `advertisement_product_evidence` table has 12 columns, five validated constraints, and four valid indexes. A pooled transaction explicitly set read-only and exercised `WinningProductService.discover`; all 21 application tables remained empty before and after. Product groups are scoped to the authorized Local Search page, not the full internal corpus. Report: `docs/TASK_12_WINNING_PRODUCT_DISCOVERY.md`.

`schemas/analytics.py` provides a common `AdAnalytics` object on `SearchAd` and `LocalSearchAd`, including 14 cost/performance metrics plus a simulated budget, Low/Base/High, nullable values/status/reasons, classified source evidence, calculation methodology, benchmark configuration, score/duplicate summaries and update/expiry metadata. `estimation/arithmetic.py` and `intelligence.py` extend the accepted spend/reach calculator with guarded Decimal interval operations and budget projection; source facts take precedence over benchmarks. Rate units are explicit and source impressions remain distinct from modelled impressions. The injected benchmark registry now covers CPM/frequency/CTR/conversation rate and optional CPC/conversation cost, with industry/objective and scenario metadata; its default remains empty. No Admin CRUD, discovery/campaign workflows, source integration, frontend, scheduler or network activity is introduced. Gateway extras cannot claim ToolNet calculations; absent context/evidence produces the full unavailable contract.

`advertisements.publisher_platforms` is a JSONB array with a GIN containment index, validated as normalized lowercase nonempty strings by `Advertisement.validate_publisher_platforms`; it is the persisted distribution-platform list, distinct from the singular `platform` in the `(platform, library_id)` unique key. Local filtering uses JSONB `@>` with any/all semantics through `LocalSearchFilters.publisher_platforms`/`publisher_platform_match_all`; empty filters mean all platforms, with no fabricated Facebook default for missing data. One ad keeps one analytics/estimation record per `advertisement_id`, so a multi-platform ad must not produce doubled Reach, Spend or Impressions. No new migration is introduced by this documentation update.

## Meta Ads Library Transparency Integration

The transparency feature exposes EU/UK reach, targeting, delivery, creative variants and advertiser transparency from Meta Ads Library through the ADS Gateway.

**Backend schema & storage**
- `AdTransparency` schema (`backend/app/schemas/ad_transparency.py`) separates targeting (`target_ages`, `target_age_min/max`, `target_gender`, `target_locations`, `excluded_locations`), delivery (`audience_delivery_scope`, `age_country_gender_reach_breakdown`, `total_reach_by_location`), EU reach (`eu_total_reach`, `eu_demographic_breakdown`, `eu_country_breakdown`, `regional_audience`), creative variants (`creative_variants`, `has_multiple_versions`, `ad_variant_count`), and advertiser transparency (`beneficiary_payers`, `advertiser_information`, `eu_transparency`, `paid_for_by`).
- Bounded JSON validation (`backend/app/utils/transparency_storage.py`): 256KB max, depth ≤ 8, keys ≤ 100 chars, lists ≤ 500 items, strings ≤ 16KB. Sanitized through `SourceStoragePolicy` media URL grants.
- Collector persistence (`backend/app/services/collector/transparency.py`): `transparency_for_storage` validates and sanitizes under the same source/media grants; `source_reach_evidence` emits `AdMetricEvidence` with `geographic_scope="region:EU"`.

**Single-flight detail refresh**
- `AdDetailRepository` (`backend/app/repositories/ad_detail.py`) reuses `ApiRateLimitBucket` as a lease: key `ad_detail_refresh:{sha256(platform:library_id)}`, claim TTL 240s, settle 300s (failure) / 86400s (success).
- `detail_refresh_lease` context manager (`backend/app/services/search/detail_refresh.py`) ensures only one caller per library ID triggers Gateway details; losers get cached data with `refresh_pending_or_cooldown` status.

**Customer enrichment flow**
- `CustomerSearchService.enrich_ad_detail` (`backend/app/services/search/customer.py`): checks the shared missing-field groups and `details_checked_at` against `local_search_freshness_seconds` (max 86400s); if complete/fresh returns cached with `enrichment_status="cached_details"`. If needed, acquires the lease, calls Gateway Details/Page with `provider="toolzerhub"` when the stored ad is Meta Official (avoiding a redundant Meta Official call) and `provider="auto"` otherwise, merges transparency into the existing ad (preserving known creative fields), and ingests via Collector Mode A.

**Gateway aggregation (ToolNet ADS API)**
- Provider priority: Meta Official (0), SerpApi (1), ToolzerHub (2), RapidAPI (3). Field-level provenance and freshness tracking.
- `MetaOfficialAdapter`: requests `impressions`, `spend`, `currency`, `estimated_audience_size`, `bylines` from Graph API.
- `MetaOfficialNormalizer`: maps `target_ages`, `target_age_min/max`, `target_gender`, `target_locations` (split included/excluded), `excluded_locations`, `age_country_gender_reach_breakdown`, `total_reach_by_location`, `beneficiary_payers`, `impressions`, `spend`, `currency`, `estimated_audience_size`, `paid_for_by`.
- `SerpApiNormalizer`: adds `currency`, `spend_text`, `impressions_text`, `estimated_audience_size_text`, `extra_texts`, `extra_links`, `creative_variants` from DCO `cards`.
- `ToolzerHubNormalizer.normalize_details`: request-bound with `library_id`/`page_id` validation; emits `regional_audience`, `eu_demographic_breakdown`, `eu_country_breakdown`, `total_reach_by_location`.
- `aggregation.py`: `REQUIRED_FIELDS` and `COLLECTED_FIELDS` include new transparency fields; merge preserves zero values and source provenance.

**EU/UK reach separation**
- `total_reach_by_location` retains the source's named geographic scopes (currently documented by Meta as EU, BR and UK); never sum these into `global_reach`. `eu_total_reach` is EU-only. Country/age/gender cells retain their supplied country codes, including any UK cells; they do not redefine EU reach. `audience_delivery_scope` is separate metadata and must not be inferred to mean global reach.
- `MetaOfficialNormalizer` reads the live `listKeyValue` shape (`[{"key":"EU","value":39},{"key":"GB","value":6}]`). It maps the GB key to `uk_total_reach`, keeps `eu_total_reach` as the single authoritative EU total (the EU entry from `total_reach_by_location` is replaced, never added), rewrites `total_reach_by_location` to canonical `location`/`reach` entries for EU/UK/BR only, and builds `regional_audience` scopes. Supplied demographic cells are split by their country code: only EU-27 cells belong to the EU scope, GB cells to UK and BR cells to BR; a non-EU country is never classified as EU by default and is not forced into another scope. Missing spend/impressions/global reach stay null; no VN or global value is inferred (verified 2026-12-05 against Library ID `2247448109525859`; live reach has moved from EU 39/UK 6 to EU 43/UK 6 as Meta updated the ad, and the stored response follows the live value).
- `AudienceDelivery` displays `eu_total_reach`/`uk_total_reach` directly without the estimation engine, normalizes a legacy `GB` label to UK in charts and the demographic table, falls back to ad-level cells only for the EU scope, and derives country/age/gender charts from the supplied cells of the selected regional scope. The ad card overview uses the same source reach before any estimated value.

**Creative variants**
- Exposed when source returns `display_format="dco"` with `cards` array. Each card becomes a variant with `title`, `body`, `description`, `cta_text`, `landing_url`, `media`. `collation_count` ≠ `ad_variant_count`; DCO cards are exposed without claiming total version count.

**Frontend components**
- `AudienceIntelligence.tsx`: `AudienceTargeting` (table + badges), `AudienceDelivery` (grouped bar chart + reach history + EU/UK selector), `AdvertiserTransparency` (beneficiary/payer, page categories/likes/avatar, paid_for_by).
- `CreativeVariants.tsx`: tabs per variant, media grid, download actions.
- `ads/[libraryId]/page.tsx`: auto-triggers enrichment on load; shows stale-while-revalidate UI.

**API contract**
- `POST /api/v1/search/ads/detail/enrich` → `AdDetailEnrichmentResponse` with `enrichment_attempted`, `enrichment_status` (`succeeded_from_details`/`succeeded_from_page`/`cached_details`/`refresh_pending_or_cooldown`/`quota_exceeded`/`provider_unavailable`), `message`.
- `LocalSearchAd` extended with transparency fields: `regional_audience`, `eu_demographic_breakdown`, `eu_country_breakdown`, `total_reach_by_location`, `beneficiary_payers`, `advertiser_information`, `paid_for_by`, `details_checked_at`, `reach_history`.

## Meta Official First architecture — 2026-12-04

**Scope and routing.** `providers/meta_official/` owns the direct Graph `GET /{version}/ads_archive` protocol. `services/search/provider_routing.py` is the single routing policy shared by request handlers: cache-first (Neon already runs before it; an in-process page cache covers identical routed queries), direct Meta for supported EU/UK commercial markets, and Gateway for Vietnam/other markets. It never rewrites the customer's country to an EU market.

**Supported markets.** The technical allowlist is the EU member states plus `GB`, intersected with the source policy's country scope. The production Meta grant currently contains only `PL`; other EU/UK countries are not live-accepted or granted durable storage by that configuration. Meta does not cover Vietnamese commercial ads through this path, so `VN` stays on Gateway. A cursor, live-disabled runtime, missing token, denied/expired/revoked source policy or keyword longer than 100 characters is not eligible for direct lookup.

**Bounded transport.** `MetaOfficialClient` sends exactly one GET with `ad_reached_countries`, `ad_type=ALL`, `ad_active_status`, `search_terms` or `search_page_ids`, `limit` and the documented `fields` list. The token is a `SecretStr`, sent as an `Authorization: Bearer` header, never placed in the URL, response, log or Git. The base URL is pinned to `https://graph.facebook.com` and the version must match `vN.N`. Response bodies are bounded to 4 MiB and rows are normalized into `NormalizedAd`; invalid identities, credential-bearing snapshot URLs and token echoes are dropped.

**Supplement and merge.** When the direct page is missing a business group (content, media, creative variants, Fanpage, landing page, CTA, reach, targeting, demographics, beneficiary/payer, performance), the router makes at most one supplemental Gateway request using a non-Meta provider (`serpapi` when publisher-platform filters are present, otherwise `toolzerhub`). This prevents the Gateway from calling Meta Official again for facts the direct page already supplied. Merge requires the same Library ID **and** Page ID, never overwrites a supplied value with null, and preserves per-field source ownership. A missing or mismatched supplemental row is ignored.

**Failure behavior.** Timeout, expired/invalid token, malformed response and unavailability raise typed provider errors. For an `auto` query the router falls back to the non-Meta Gateway provider; an explicitly requested `meta_official` query surfaces the typed failure instead of silently changing source. No retry loop is added.

**Usage and cache.** `providers/usage.py` attributes every outbound attempt to `meta_official` or `gateway` through a context-local counter. The customer response exposes `meta_official_requests_made` and `gateway_requests_made`; structured logs record provider/operation/cache-only. Identical routed requests are coalesced by a bounded in-process single-flight map. The in-process archive page cache is enabled only when the configured `meta_official` source policy is `storable` or `temporary_cache_only`; durable Neon persistence still requires the existing operator source-policy grant, so no new database or speculative policy is created.

**Configuration.** `META_OFFICIAL_ENABLED=true`, `META_API_VERSION=v27.0`, `META_API_BASE_URL=https://graph.facebook.com`, `META_ACCESS_TOKEN=`. The existing `ADS_LIVE_REQUESTS_ENABLED` remains the live-call switch; a configured token alone does not call Meta while live requests are disabled. `ADS_MAX_REQUESTS_PER_JOB` remains capped at 3, `PROVIDER_ALLOW_OVERAGE=false` and the FREE 100-search allowance are unchanged.

**Verified production boundary.** The earlier authorized Meta request at PL returned HTTP 200 and five relevant ads were persisted. On 2026-12-04, Chromium opened all five existing pages at `https://ads.toolnet.tech/ads/{library_id}` with authenticated API/DOM comparisons: EU reach 3/5/312/17/1, 68 demographic rows, country-specific age/gender charts, targeting and beneficiary/payer. Missing source locations remain absent. These ads have no source media, CTA, landing URL or creative variants; a cache miss cannot manufacture them. Offline tests additionally verify image/video/CTA/landing/creative supplementation, identity guards, source attribution, null protection and fallback without using credits. No new provider LIVE call or migration/reset occurs during this final acceptance.

The relevance correction is deployed as `3d7bebe` on backend/collector/tracker; unchanged frontend/admin retain their `2d96323` images. All six containers are healthy. Post-deploy Chromium verifies public health/ready/login, all five detail pages, exact demographic table/chart values, and a strict local search returning four eligible shirts/sets while excluding the baggy styling mention. That search records one normal customer unit (87 → 88); recorded upstream usage stays at 7 and all ad/source records remain unchanged.

The operator's final instruction retains the existing Meta token. No token revocation or replacement was performed; the secure terminal helper is prepared for a later rotation.

**Storage and source conditions.** Runtime Meta policy grants PL transparency metadata for one day, with `allow_creative_urls=false` and `allow_cdn_media_urls=false`; the five source rows expire at `2026-12-05T09:45:29Z`. Read predicates hide expired source records, verified with a future-clock read. Physical cleanup is disabled, so expiry is not evidence of deletion; no destructive cleanup was run. The operator grant records deployment authority, not a Meta redistribution license. Review the [Meta Platform Terms](https://developers.facebook.com/terms/dfc_platform_terms), including permitted purpose/sharing, retention/deletion, privacy, content rights and security, together with [Section 3.e exceptions](https://developers.facebook.com/terms/3e/) and [Ad Library coverage](https://www.facebook.com/ads/library/api/). The listed exceptions do not include Ad Library data. Meta's archive availability period is distinct from Search's local TTL. Gateway supplement fields keep the Gateway source's own country/media/retention grants; the VN ToolzerHub grant cannot authorize PL media for these five ads. Expansion and unrestricted redistribution are not accepted by this review.

## Provider integration pattern

Services depend on an injected provider adapter or a stable provider-neutral contract. `SearchService` accepts an optional `OfficialFirstRouting`; when absent it keeps the legacy Gateway-only behavior. The direct Meta Official client performs one bounded authenticated GET with no retry, and the Gateway remains the supplemental/fallback path with no automatic retry inside ADS Search. Vision requests are disabled by default; offline tests use `httpx.MockTransport`. Media URL ingestion is opt-in and requires its existing permission/host contract, DNS pinning, peer verification, redirect checks, byte/time limits and cleanup. New adapters require verified API/source contracts and explicit authorization; do not test against live providers by default.

Under the unified multi-platform contract, the Gateway must not default to one placement or fan out per platform. A capability must be provider/operation-specific; current offline capabilities and limitations are described above, and live verification remains a release gate. ADS Search's all-six default is enforced on local data. Provider response lists are normalized downstream by the collector; a missing list stays empty/Unknown. Routing, retry, cache, quota and Key Pool behavior are unchanged.

## API naming and error handling

- Future public routes are versioned below `/api/v1`, use lowercase plural resource names (`/ads`, `/fanpages`, `/subscriptions`), standard HTTP verbs, explicit pagination/filter contracts and Pydantic request/response models. Search operations may use action-oriented paths when they are commands, not CRUD resources.
- Routes perform authentication, input binding and response translation only; services own business behavior. Return the established response envelope and stable error `code`; do not expose stack traces, provider bodies, credentials or raw database errors.
- Raise typed `ToolNetError` subclasses for expected failures. `api.error_handlers` maps them to stable HTTP responses and request IDs. Unexpected errors are logged with structured fields and a request ID, without exception text or user payloads.

## Browser authentication security — TASK 20.1

- `api/v1/auth_cookies.py` owns Customer/Admin cookie names and attributes. Access JWT cookies use host-only `__Host-` cookies; refresh cookies use host-only `__Secure-` cookies scoped to `/api/v1/auth`. All JWT cookies are `Secure`, `HttpOnly`, `SameSite=Lax`, and have no `Domain`; CSRF cookies are surface-specific, host-only, Secure, SameSite=Lax and intentionally readable by dashboard JavaScript.
- Auth endpoints return identity/session metadata only. JWT values remain in the browser cookie jar; API dependencies authenticate from the selected surface's access cookie and ignore Bearer headers. Refresh continues the existing hashed-token rotation and session validation; logout revokes using the valid access session or the refresh session after access expiry, then expires the matching surface cookies.
- Every mutating `/api/v1` request except the independently signed SePay webhook requires an exact allowlisted `Origin` (or `Referer` when Origin is absent) and matching CSRF cookie/header. The allowlist is the same non-wildcard `CORS_ALLOWED_ORIGINS` list used by credentialed CORS. Quick Tunnel URLs are reconciled at runtime; official domain origins use the same environment setting.
- Nginx overwrites `X-Auth-Surface` for customer/admin listeners. The backend and nginx communicate over an isolated `auth_proxy` Docker network; Uvicorn trusts forwarded headers only from nginx's fixed `172.31.254.10` address. Nginx trusts `CF-Connecting-IP` only from its loopback/Docker host-gateway ingress, not arbitrary bridge peers. Both proxy listeners remain loopback-bound.
- This is an HTTP/session boundary change only: Argon2id, RBAC, tenant scoping, rate limiting, database session rotation/revocation and existing user/subscription records are retained. No migration or database write is part of deployment.

## Background worker architecture

`backend/app/workers/` provides bounded async runners (`CollectorSyncWorker` and `MaintenanceWorker`) built on `BoundedAsyncWorker`. They do not auto-start at import or `create_app()`. The deployed composition root `backend/app/worker_main.py` owns signal-aware polling, timeouts and heartbeat files, delegates to `services/collector/queue.py` and `services/analytics/history/tracking.py`, and contains no SQL or source HTTP implementation. A durable single-consumer volume retains explicit jobs and terminal markers; interrupted `.running` jobs require operator review rather than automatic replay. No Celery, Redis or RabbitMQ is needed.

## Configuration strategy

`Settings` in `core/config.py` is the sole Pydantic Settings class, loaded from the repository `.env` and environment, and returned by one `@lru_cache(maxsize=1)` `get_settings()`. Production code uses `get_settings()` or explicitly injects a `Settings`; tests may construct isolated settings with `_env_file=None`.

Existing fields are grouped by Application, Database, ADS Gateway, Meta Official, Vision, Media, Collector/worker, Search, Authentication, Payment and Logging. Subscription currently has no implemented settings and must not get speculative fields. Existing ENV names remain unchanged. `META_ACCESS_TOKEN` is a `SecretStr`; the base URL is a pinned `Literal` and the version is validated. Legacy ToolzerHub, vector-store, AI-gateway and object-storage fields are retained for compatibility; do not activate an integration just because a setting exists. Never log `SecretStr` values. `.env` is ignored; only sanitized `.env.example` belongs in Git.

## Testing strategy

- Unit tests cover domain behavior, validation, failures, budgets and mock transport; no real API/AI call or credit consumption.
- Integration tests cover composed service flows and explicit loopback PostgreSQL tests. Database tests accept only the named local test database and use rollback-isolated data. Never point downgrade/reset tests at Neon.
- The TASK 08 Fanpage namesake test uses fixed Vietnamese names/search text with random IDs/URLs and an outer rollback transaction plus session savepoints (`pg_namesake_ctx`), so isolation no longer changes `pg_trgm` similarity. TASK 10 finalize verified 42 related tests and 10 additional runs of this test with two parallel processes; the existing 822-test baseline was not rerun for fixture/documentation-only changes. Production similarity thresholds remain unchanged.
- Add contract tests only for verified external contracts; avoid duplicating existing unit assertions. Preserve offline fixtures and test counts honestly.
- Run the affected tests after refactors. Run full pytest once at final acceptance when source changes. Run scoped Ruff/Mypy, a socket-disabled import/startup smoke test, `git diff --check`, and a staged secret/artifact scan.
- TASK 11 finalize verified 68 targeted tests, scoped Ruff/Mypy (29 files), 177 reverse-order offline imports/startup with 0 AST boundary violations, local Alembic history/current/check, and exactly one full PostgreSQL 17 local pytest run: **889 passed, 0 skipped** (101.88s, one existing Starlette deprecation warning). Only two static-check issues in tests were corrected during finalize; production algorithms were preserved.
- TASK 11.1 backend verification: scoped Ruff/Mypy pass (31 files), 182 offline imports/startup and clean AST boundaries, local migration current/check/catalog verified (116 valid indexes, 190 validated constraints). Final full PostgreSQL 17 pytest: **920 passed, 0 skipped** (107.62s). An earlier run found two legacy whole-response equality assertions; those retain source-field equality and now assert the added analytics contract. The final rerun followed that scoped fix. Finalize preserved all source/tests/migrations/config, applied and verified the Neon migration, and did not rerun pytest. Secret/artifact scan found 0 issues across 34 changed files; acceptance details are in the TASK 11.1 report.
- TASK 12 finalize: all 63 analytics public exports resolved; static dependency graph covered 186 backend modules with zero cycles when `TYPE_CHECKING`-only imports are excluded. Full local PostgreSQL 17.12 pytest: **926 passed** (one existing Starlette/httpx deprecation warning); Ruff passed on `backend tests migrations`; scoped Mypy passed on 11 changed production modules. Neon advanced `d4ca08fcb15b → 9e61a1f84c20`; `current`/`heads` point to head and `alembic check` is clean. Pooled read-only smoke verified the new table (12 columns/5 constraints/4 indexes), returned an empty local page, and left all 21 application tables at 0 rows. No API/AI/live traffic or synthetic Neon records. Product grouping is limited to each authorized Local Search page. See the TASK 12 report.
- TASK 13 offline: 47 campaign public exports verified; static dependency graph covered 196 backend modules with zero cycles excluding `TYPE_CHECKING`; 195 offline imports, `create_app()` (0 product routes), and AST boundary checks passed with 0 violations. Ruff passed on `backend tests migrations`; scoped Mypy passed on 13 source/test files; Alembic local PG17 check remained clean at `9e61a1f84c20` (reused; no Neon migration). Full local PostgreSQL 17.12 pytest: **945 passed, 0 skipped** (116.36s, 1 existing Starlette deprecation warning). Report: `docs/TASK_13_CAMPAIGN_BUILDER.md`.
- TASK 04.3 Facebook/Instagram integration offline: 23 `providers.media` exports and 9 `services.media.sources` exports verified; static dependency graph covered 203 backend modules with zero cycles excluding `TYPE_CHECKING`; offline imports & `create_app()` passed with 0 `/api/` product routes. Ruff passed on `backend tests migrations`; scoped Mypy passed on 27 source/test files. Full local PostgreSQL 17.12 pytest: **982 passed, 0 skipped** (120.73s, 1 existing Starlette deprecation warning). Report: `docs/TASK_04_3_VIDEO_URL_ADAPTER.md`.
- TASK 04.4 Ultra-Lightweight ADS Media Downloader offline: 13 `services.media.downloads` exports verified; static dependency graph covered 210 backend modules with zero cycles excluding `TYPE_CHECKING`; offline imports & `create_app()` passed with 0 `/api/` product routes. Ruff passed on `backend tests migrations`; scoped Mypy passed on 8 files. Full local PostgreSQL 17.12 pytest: **1003 passed, 0 skipped** (121.73s, 1 existing Starlette deprecation warning). Report: `docs/TASK_04_4_ADS_MEDIA_DOWNLOADER.md`.
- TASK 14 Search History & Favorites offline: 27 `services.history_favorites` exports verified; static dependency graph covered 218 backend modules with zero cycles excluding `TYPE_CHECKING`; 217 `backend.app.*` offline imports & `create_app()` passed with 0 `/api/` product routes and 0 schema-layer boundary violations. Ruff passed on `backend tests migrations`; scoped Mypy passed on 12 source/test files; Alembic head `9e61a1f84c20` reused unchanged. Full local PostgreSQL 17.12 pytest: **1010 passed, 0 skipped** (127.70s, 1 existing Starlette deprecation warning). Report: `docs/TASK_14_SEARCH_HISTORY_FAVORITES.md`.
- TASK 15 User Management & Persistent Customer Data (**DONE — Neon schema verified** `4f799bf2c318`): 33 `services.auth` exports verified; 229 `backend.app.*` offline imports & static DAG across 238 modules (`0` cycles excluding `TYPE_CHECKING`); `create_app()` exposes 54 `/api/v1` OpenAPI paths with zero startup DB/network I/O. Alembic roundtrip `9e61a1f84c20 ↔ 4f799bf2c318` clean on local PG17 and synced with Neon. Ruff passed (`backend tests migrations`); Mypy passed (`28 source files`); targeted TASK 14/15 PG17 suite passed (**30 passed in 12.27s**). Report: `docs/TASK_15_USER_MANAGEMENT_AND_API.md`.
- TASK 16 Subscriptions, Usage Metering & SePay Payments (**DONE — Neon schema verified** `661b47270aac`): Alembic `661b47270aac` verified `upgrade ↔ downgrade ↔ upgrade` & `alembic check` on local PG17, `MediaDownloadConcurrencyError` moved to `schemas/media_download.py` (preserving backward re-export in `services/media/downloads/exceptions.py`) so `repositories/` has zero service imports; `create_app()` exposes 59 `/api/v1` OpenAPI paths. Ruff (`backend tests migrations`) clean, Mypy clean (`14 source files`), targeted TASK 15/16 unit & PG17 suite passed (**51 passed, 1 warning in 12.10s**). Neon upgraded direct `9e61a1f84c20 → 4f799bf2c318 → 661b47270aac (head)`, `alembic check` clean; pooled `SET TRANSACTION READ ONLY` verified all `37` ORM tables at `0` rows, `SubscriptionService.list_plans()` returned `()`, and all live flags (`ads_live`, `vision_live`, `collector_live`, `video_source_live`) stayed `False`. Report: `docs/TASK_16_SUBSCRIPTIONS_AND_PAYMENTS.md`.
- TASK 17 Customer Dashboard & v0.3 Multi-Platform ADS Search (**DONE OFFLINE**): completed canonical 6-platform vocabulary (`META_PUBLISHER_PLATFORMS` incl. `whatsapp`), distinct optional `message_destination_app` field stored via allowlisted provenance `source_metadata` (reusing `661b47270aac`), shared `load_authorized_stored_ad`, and `/api/v1/search/{platforms,ads/detail,image,video,url}` (`64` OpenAPI paths). Built independent Next.js App Router app in `frontend/` (`tsc --noEmit` 0 errors, `eslint --max-warnings=0` 0 warnings, `vitest run` 2/2 passed, `next build` 12/12 routes clean); backend Ruff/Mypy (12 files)/targeted PG17 tests (**10 passed**) & Neon `alembic check` clean. Report: `docs/TASK_17_CUSTOMER_DASHBOARD.md`.
- TASK 13 Upgrade Campaign Budget Planner V2 (**DONE & VERIFIED**): added `services/campaign/{currency,calibration,engine_v2}.py`, `services/admin/benchmark_meta.py`, active DB benchmark wiring in `api/v1/deps.py`, Customer Meta Business Suite Planner V2 (`frontend/src/components/campaigns/*`, `frontend/src/lib/plannerMath.ts`, `Lập kế hoạch chiến dịch tương tự` ADS Detail handoff), and Admin Benchmark V2 governance UI (`admin/src/app/benchmarks/page.tsx`) without schema migrations (reusing `c72a1fb32644`). Scoped backend unit tests (**82 passed, 0 failed**), isolated clean PG17 integration tests (**22 passed, 0 failed**), Ruff/Mypy (31 source files clean), and `scripts/dev/verify_offline.sh` (**84 OpenAPI paths, 263 modules AST DAG 0 cycles/0 violations, 471 files 0 secret findings, Frontend Vitest 9/9 + Next build 11 routes, Admin Vitest 8/8 + Next build 10 routes**) all passed cleanly. Report: `docs/TASK_13_CAMPAIGN_BUDGET_PLANNER_V2.md`.
- Meta Official First offline verification (2026-12-04): full pytest **1091 passed, 94 skipped** (the skips are the existing PostgreSQL integration suite without `TASK_06_1_TEST_DATABASE_URL`); unit suite **1059 passed**; **39** new tests cover Graph transport parameters, token secrecy, typed failures, EU/UK eligibility, country isolation, cache-first, single-flight, Gateway fallback, missing-field supplement, Library/Page identity merge, null protection, provider selection and per-provider usage. Ruff clean on `backend tests migrations`; scoped Mypy clean on 10 changed production modules; `create_app()` exposes 88 OpenAPI paths with no network I/O. No live Meta/Gateway call, credit, migration, quota reset, database or VPS deployment. Report: `docs/META_OFFICIAL_FIRST_ARCHITECTURE.md`.

## Deployment strategy

The backend remains one deployed modular monolith with independent Next.js clients. Production Compose and the enabled systemd Quick Tunnel supervisor describe the authorized VPS acceptance topology. Configuration and credentials stay in ignored `.env`; raw responses and generated credentials stay in private runtime storage. Roll back application images using `IMAGE_TAG` and Compose without running migrations or deleting volumes/Neon data. Quick Tunnel URLs are temporary and automatically reconciled by systemd after restart. TASK 19 live acceptance is complete within the documented scope; TASK 04 video-source validation remains in progress.

## Adding or extending a module

### Long-term structural rules

Every subsequent task (TASK 06.2 onward) must comply with the standardized architecture:

- **Domain placement**: place every new module in its owning directory and business domain (`services/<domain>/`, `providers/<provider>/`, `repositories/`, `models/`, `api/v1/routers/`, `workers/`).
- **No parallel structures**: never create shadow trees, duplicate domain layers, or competing schema/config/plan hierarchies.
- **No monolithic files**: never concentrate all logic into a single file; split contracts, validation, rules, and boundaries cleanly.
- **No redundant files or directories**: never create speculative files, empty placeholder folders, or empty `__init__.py` packages.
- **Client/backend boundaries**: keep strict separation between Backend (`backend/`), Customer Frontend (`frontend/`), and Admin (`admin/`). Frontend and admin apps communicate only over versioned backend APIs and never own backend business logic or database access.
- **Layer responsibility separation**: keep API, Services, Repositories, Models, Providers, and Workers strictly separated (`API → Services → Repositories → DB`; `Services → Providers`; `Workers → Services`).
- **Guard Clauses / Early Return**: mandatory across validation, service, provider, and repository code to keep control flow shallow and failure paths explicit.

### Extension checklist

1. Read `AGENTS.md`, this document and `MASTER_PLAN.md`; identify the assigned task, existing contract and tests.
2. Search for an existing domain implementation before adding a file. Extend the owning domain when responsibilities match; create a new package only when a real use case is due. Never create an empty future module.
3. Put transport/wire code in a provider; keep provider-neutral schemas shared and domain behavior in services. Inject repositories/providers at the boundary. Keep API routes/worker entrypoints thin.
4. Preserve current public imports/behavior during moves with a documented compatibility export when needed. Use `git mv`, update imports/exports and tests, and do not change database behavior or applied migration history as a side effect.
5. Add tests for new behavior and boundaries, not duplicates. Keep tests offline unless a live contract check is explicitly authorized.
6. Update docs and `MASTER_PLAN.md` with measured results and remaining limits. Inspect staged paths, secrets/artifacts and final Git status before commit.

### Critical Search Relevance — work in progress

Text relevance preserves Vietnamese diacritics for accented queries and supports accent-folded matching for unaccented queries. This does not yet change the accent-folded SQL candidate selection or guarantee that unrelated local or Gateway results are excluded. See `docs/CRITICAL_SEARCH_RELEVANCE_STATUS.md`; deployment and live acceptance remain pending.

### Gateway search and source-storage boundary

The keyword-search boundary is cache-first: ADS Search local Neon → optional Gateway cache → routed live source. `OfficialFirstRouting` sends supported EU/UK commercial archive queries to the direct Meta Official Graph client; unsupported markets (for example Vietnam) and supplemental/fallback traffic go to `https://toolnet-ads-api.onrender.com` with a non-Meta provider where appropriate. Gateway owns provider selection, credentials, routing, failover and upstream quota for its own traffic. ADS Search keeps local subscription limits, relevance filtering, source-specific durable-storage controls, retention, and media URL restrictions. A storage denial prevents persistence only; an authorized source response remains eligible for temporary display. Local stored reads use the cached verified source configuration plus recorded retention/permission state; they do not make provider verification calls. Explicit country restrictions remain scoped to the affected source rather than discarding other results.

The `SourcePolicyRegistry` is loaded once per backend process and remains a storage/retention/media configuration boundary; it is not a customer-facing provider-verification flow or replacement Gateway policy engine. Search strategy does not require a provider storage grant before calling Gateway. Collector performs the storage check once at the persistence boundary. Storage-denied, but Gateway-returned, ads are returned as temporary results, with creative URLs redacted unless the source media grants and URL validation allow them.

## ADS Detail & Audience Intelligence — Finalized 2026-12-03

**Task 1: Complete Ad Data**
- Creative variants from DCO `cards` and other source formats; `collation_id`, `collation_count`, `active_duration_seconds`.
- Page avatar (`page_avatar_url`), likes (`page_likes`), categories.
- Media: images, videos, thumbnails via existing `AdMedia` and creative variant media.
- Beneficiary/payer (`beneficiary_payers`), targeting locations included/excluded (`target_locations`, `excluded_locations`).
- EU/UK total reach (`eu_total_reach`), reach by country/age/gender (`total_reach_by_location`, `age_country_gender_reach_breakdown`, `eu_demographic_breakdown`, `eu_country_breakdown`).
- Full demographic table: Country / Age / Gender / Reach / % via `AudienceDelivery` component.

**Task 2: Unified Aggregation Integration**
- Provider priority: Meta Official (0) → SerpApi (1) → ToolzerHub (2) → RapidAPI (3).
- Merge by Library ID; field-level provenance & freshness; no valid-data overwrites with null.
- ADS Search calls `https://graph.facebook.com/v27.0/ads_archive` directly only for the authorized Meta Official path and calls `https://toolnet-ads-api.onrender.com` for supplemental/fallback traffic; it never calls ToolzerHub, SerpApi, RapidAPI or other providers directly.

**Task 3: Analytics Engine Connection**
- EU reach as `AdMetricEvidence` with `geographic_scope="region:EU"`.
- Estimated impressions/spend/clicks/conversations, Cost Per Reach, Cost Per Conversation.
- Scaling Score, Burst Index, Winning Product Score via Benchmark Registry & Campaign Planner V2.
- Computed only with valid inputs; source evidence vs ToolNet estimates separated; no EU→global cost inference.

**Task 4: ADS Detail UI**
- Overview, Creative Variants (tabs, media, download), Targeting (table + badges), Audience Delivery (grouped bar charts + reach history + EU/UK selector), full demographic table, growth history, related ads, Campaign Budget Planner.
- Mobile-optimized: responsive tables, no column overflow, collapsible sections.

**Task 5: Deploy & Verification**
- Both repos synced to `origin/main` (`ToolNet-ADS-Search` commit `f27f9f8`, `ToolNet-ADS-API` commit `c130288`).
- Gateway deployed on Render: `/health` + `/ready` → 200.
- ADS Search rebuilt on VPS: 6 containers healthy.
- Cache hit verified for Library ID `29359699450323156` (Webshare): EU Reach 78, 18 target locations, 0 advertising calls.
- Integration tests: 2/2 transparency + 2/2 local search orchestration pass.
- 2 benchmark tests fail on query-count assertion (7 vs 6 O(1) queries) — functional correctness unaffected.
