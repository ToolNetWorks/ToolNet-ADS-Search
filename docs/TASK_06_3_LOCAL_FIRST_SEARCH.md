# TASK 06.3 — Local-first Search & PostgreSQL Search Index

Updated: 2026-12-02 (UTC+7)<br>
Status: **DONE OFFLINE** (within TASK 06.3 scope) | **NEON MIGRATION PENDING** (revision `dc37bcce0f99` tested on local PostgreSQL 17 only; Neon not touched).<br>
Task Progression: TASK 06.1 **DONE**, TASK 06.A **DONE**, TASK 06.2 **DONE OFFLINE**, TASK 06.3 **DONE OFFLINE**, TASK 06.4 **NEXT**, TASK 06 overall **IN PROGRESS**, TASK 04 **IN PROGRESS**, total roadmap progress **4/19**.

---

## 1. Đánh giá PostgreSQL Search Index & Tiếng Việt

### 1.1 Đánh giá index từ TASK 06.1 (`188e470f575e`)

Index FTS gốc `ix_advertisements_search_text_fts` (`GIN` trên `to_tsvector('simple'::regconfig, COALESCE(title,'') || ' ' || COALESCE(body,'') || ' ' || COALESCE(description,''))`) được giữ nguyên để đảm bảo tương thích ngược nhưng có 4 giới hạn nghiệp vụ:
1. Cấu hình `'simple'` giữ nguyên dấu thanh tiếng Việt (`'dép'` ≠ `'dep'`, `'trâu'` ≠ `'trau'`), không gộp `Đ/đ` về `d` (`'đẹp'` ≠ `'dep'`), và phân biệt Unicode NFC (`'dép'`) với NFD (`'de\u0301p'`).
2. Không đánh chỉ mục tên Fanpage (`fanpages.page_name`), tên miền xác minh (`domains`), hoặc khóa định danh (`library_id`, `page_id` độc lập).
3. Ghép chuỗi `title || ' ' || body || ' ' || description` khiến `phraseto_tsquery` có thể khớp giả xuyên biên trường (`title="Dép"`, `body="nam"`).
4. Không có chỉ mục cho JSONB `publisher_platforms` hoặc `first_seen_at DESC`.

### 1.2 So sánh công nghệ trên PostgreSQL 17.12

| Công nghệ | Đánh giá thực nghiệm trên PostgreSQL 17.12 | Quyết định trong TASK 06.3 |
|---|---|---|
| **PostgreSQL Full-Text Search (`to_tsvector` + GIN)** | Tokenize nhanh từ ngắn lẫn cụm nhiều từ (kể cả từ 1–2 ký tự tiếng Việt như `"áo"`, `"ví"`, `"đồ"`), hỗ trợ trọng số `setweight` (`A`/`B`/`C`) và Bitmap Index Scan. | **Chọn làm đường tìm kiếm chính** trên cột `search_vector` (`GENERATED ALWAYS AS ... STORED`) và `ix_fanpages_page_name_fts`. |
| **`tsquery` (`plainto_tsquery` vs `to_tsquery`)** | `plainto_tsquery` an toàn với chuỗi người dùng nhập bất kỳ, không lỗi cú pháp khi chứa ký tự đặc biệt; `to_tsquery` thô dễ lỗi parser. Với `exact_match`, kết hợp GIN `plainto_tsquery` để thu hẹp ứng viên + kiểm tra ranh giới token từng trường riêng biệt (không nối trường). | **Chọn `plainto_tsquery('simple', normalized_query)` + exact per-field boundary check**. |
| **`ts_rank` vs `ts_rank_cd`** | `ts_rank` tôn trọng trọng số `{0.1, 0.2, 0.4, 1.0}` (`title > body > description`) và chuẩn hóa độ dài (flag `1`); `ts_rank_cd` đánh giá mật độ phủ và dễ trả `0` khi không đủ cặp token liền kề. Kết hợp `ts_rank` + boost cụm từ/định danh quy đổi về integer basis points (`relevance_bp` `bigint`) để keyset pagination không bị sai số dấu phẩy động. | **Chọn `ts_rank(..., 1)` + `relevance_bp` (`bigint`)**. |
| **`pg_trgm` (`v1.6`)** | Hỗ trợ khớp chuỗi con infix (`LIKE '%thoitrang%'`) và tương đồng ký tự qua GIN `gin_trgm_ops`; hạn chế với từ 1–2 ký tự (`< 3` ký tự không sinh trigram). | **Kích hoạt `pg_trgm`** trên `advertisements.title_normalized`, `fanpages.page_name_normalized`, và `domains.registrable_domain` (verified only) để bổ trợ FTS. |
| **`unaccent` vs Normalized Search Fields** | Kiểm tra thực tế cho thấy `unaccent.rules` (1.650 dòng, có 99 combining marks và `Đ/đ → D/d`) hỗ trợ NFD và `Đ/đ`; tuy nhiên `unaccent(text)` có volatility `STABLE` (không phải `IMMUTABLE`), đòi hỏi hàm SQL wrapper `IMMUTABLE` không được `alembic check` quản lý tự nhiên và có thể lệch nhẹ so với `normalize_text` của Python (`NFKD` + `casefold` + `đ→d` + bỏ dấu câu). | **Chọn Normalized Search Fields** (`title_normalized`, `body_normalized`, `description_normalized`, `fanpages.page_name_normalized`) đồng nhất 100% với `backend/app/utils/text_normalization.py` + `search_vector` (`TSVECTOR STORED`), giữ nguyên `IMMUTABLE` và sạch với `alembic check`. |

### 1.3 Alembic Revision Mới (`dc37bcce0f99`) — **NEON MIGRATION PENDING**

Tạo revision mới `migrations/versions/dc37bcce0f99_add_local_search_normalized_fields_and_.py` (`down_revision = '188e470f575e'`, giữ nguyên revision `188e470f575e`):
- Bật extension `pg_trgm` (`CREATE EXTENSION IF NOT EXISTS pg_trgm`).
- Thêm cột `title_normalized`, `body_normalized`, `description_normalized`, `search_vector` (`TSVECTOR GENERATED ALWAYS AS (...) STORED`) trên `advertisements` và `page_name_normalized` trên `fanpages` (kèm đồng bộ tự động ở ORM events + bulk `pg_insert` upserts + backfill trong migration).
- Thêm các index mới không trùng lặp:
  - `advertisements`: `ix_advertisements_search_vector` (`GIN`), `ix_advertisements_title_norm_trgm` (`GIN gin_trgm_ops` partial), `ix_advertisements_library_id` (`B-tree`), `ix_advertisements_page_id` (`B-tree` partial), `ix_advertisements_publisher_platforms` (`GIN`), `ix_advertisements_first_seen_at` (`B-tree DESC`).
  - `fanpages`: `ix_fanpages_page_name_fts` (`GIN`), `ix_fanpages_page_name_trgm` (`GIN gin_trgm_ops` partial).
  - `domains`: `ix_domains_verified_registrable_trgm` (`GIN gin_trgm_ops` partial `verification_status = 'verified'`).
- Kiểm thử trên PostgreSQL 17 local (`toolnet_ads_search_test`): `alembic upgrade head` → `alembic check` (`No new upgrade operations detected.`) → `alembic downgrade 188e470f575e` → `alembic upgrade head` → `alembic check` đều pass.
- **NEON MIGRATION PENDING**: Chưa chạy migration `dc37bcce0f99` trên Neon trong task này theo đúng ràng buộc.

---

## 2. Kiến trúc Module & Luồng Local-first Search

Mở rộng trực tiếp trong domain hiện có (`API → Services → Repositories → DB`, `Services → Providers`):

- `backend/app/utils/text_normalization.py`: chuẩn hóa Unicode NFC/NFD, `casefold()`, `Đ/đ → d`, gộp khoảng trắng dư thừa; tái sử dụng bởi `models/`, `repositories/`, và `services/search/relevance.py`.
- `backend/app/repositories/ad_search.py` (`AdSearchRepository`): truy vấn SQL duy nhất trong repository (0 import từ `services/` hoặc `api/`). Dùng CTE `UNION` qua các nhánh có index (FTS `search_vector`, Fanpage FTS/trigram, B-tree `library_id`/`page_id`, Verified Domain, Title trigram), lọc `advertisement_sources` fail-closed, keyset cursor pagination, projection cột cần thiết, hydration theo lô `O(1)` (tối đa 4 query phụ theo `ad_ids`), và `set_config('statement_timeout', ..., true)` theo transaction.
- `backend/app/services/search/local_schemas.py`: contracts `LocalSearchFilters`, `LocalSearchQuery` (kèm `from_search_query` cho Keyword/Vision/Video), `LocalSearchAd` (kế thừa `SearchAd` / `NormalizedAd`, giữ tương thích `MatchingEngine`), `FreshnessAssessment`, `CoverageAssessment`, `UpstreamAccessContext`, `LocalFirstSearchRequest`, `LocalFirstSearchResponse`. Các filter chưa triển khai (TASK 07–11: `scaling_score_*`, `estimated_spend_*`, `estimated_reach_*`, `duplicate_count_*`, `burst_index_*`) fail explicit với `UnsupportedFilterError`.
- `backend/app/services/search/pagination.py`: thêm `local_query_fingerprint`, `encode_local_cursor` (`local.v1.<base64url>`), `decode_and_validate_local_cursor`; tách biệt hoàn toàn khỏi Gateway cursor, không bao giờ gửi local cursor sang Gateway. Giới hạn nhất quán: keyset phản ánh snapshot đã commit tại thời điểm đọc; nếu có ingestion mới giữa các trang có thể dịch ranh giới trang, trong khi tie-breaker `(last_seen_at DESC, id DESC)` đảm bảo không trùng/bỏ sót trên snapshot tĩnh.
- `backend/app/services/search/local.py` (`LocalSearchService`): kiểm tra `local_search_enabled`, giới hạn `local_search_max_page_size`, validate cursor, áp dụng `SourcePolicyRegistry` (fail-closed mặc định), map timeout SQLSTATE `57014` sang `LocalSearchTimeoutError`.
- `backend/app/services/search/freshness.py` (`evaluate_freshness_and_coverage`): đánh giá độ mới từ toàn bộ tập trả về (`fresh` / `partial_stale` / `stale` / `empty`; không dùng giờ đọc DB làm `last_observed_at`, không lấy 1 quảng cáo mới để suy cho toàn bộ tập), phân biệt phạm vi hẹp (định danh / `page_id` / `verified_domain` / ≥3 filter) và luôn kèm disclaimer không bao phủ toàn bộ Meta Ads Library.
- `backend/app/services/search/strategy.py` (`LocalFirstStrategy`): điều khiển `local_only`, `auto`, `refresh`. `AUTO` không bao giờ gọi Gateway khi browse (`keyword=None`), khi phân trang cursor, khi `ads_live_requests_enabled=false`, khi `collector_enabled=false`, hoặc khi thiếu quyền/budget/quota/source policy; `REFRESH` fail-closed với typed exception trước HTTP.
- `backend/app/services/search/orchestration.py` (`LocalFirstSearchOrchestrator`): Local Search (TX 1) → Strategy → Gateway qua `SearchService` hiện có ngoài transaction DB (tối đa 1 trang mặc định, cap `page_size`, không retry POST, không gọi detail hàng loạt) → `CollectorService.ingest_search_response` (Mode A, 0 Gateway calls) → re-query Local Search (TX 2) → trả `LocalFirstSearchResponse` phân biệt rõ `data_source` (`local` / `gateway` / `hybrid`) và không bao giờ gắn `gateway_cache_state="hit"` cho kết quả Neon.

---

## 3. Source Policy Enforcement & Blocker Schema (Section 12)

- **Kiểm tra tại thời điểm truy vấn**: `AdSearchRepository` bắt buộc quảng cáo phải có ít nhất một `advertisement_sources` thuộc `SourcePolicyRegistry.storable_providers()`, có `retention_policy IN ('allowed', 'until_expiry')`, chưa quá hạn `retention_expires_at > evaluated_at`, `permission_status` không thuộc nhóm thu hồi/chưa xác minh (`revoked`, `denied`, `unknown`, `unverified`, `expired`, `cache_only`, `suspended`), và nằm trong `allowed_countries` của provider.
- **Creative URL redaction**: kiểm tra từng `creatives.source_provider` với `SourcePolicyRegistry` và cờ `allow_creative_urls`.
- **Blocker đã ghi nhận & phương án fail-closed**: bảng `advertisements` và `fanpages` hợp nhất dữ liệu theo `(platform, library_id)` / `(platform, page_id)` và **chưa có cột provenance theo từng trường** (ví dụ `title_source_provider`, `body_source_provider`, `impressions_source_provider`). Do đó khi một quảng cáo có nhiều nguồn mà có **bất kỳ nguồn nào hết hạn, bị thu hồi hoặc không còn quyền trong `SourcePolicyRegistry`**, hệ thống áp dụng **fail-closed (`~exists(...)` nguồn không hợp lệ)** để không rò rỉ dữ liệu đã hết quyền lưu trữ/sử dụng.

---

## 4. Configuration (`Settings` & `.env.example`)

Bổ sung đúng 6 biến cấu hình được validate trên `Settings` (không tạo Settings song song):
- `LOCAL_SEARCH_ENABLED=true`
- `LOCAL_SEARCH_DEFAULT_MODE=local_only`
- `LOCAL_SEARCH_MIN_RESULTS=10` (1..100)
- `LOCAL_SEARCH_FRESHNESS_SECONDS=86400` (1..2,592,000)
- `LOCAL_SEARCH_MAX_PAGE_SIZE=100` (1..100)
- `LOCAL_SEARCH_MAX_UPSTREAM_PAGES=1` (1..3)

---

## 5. Benchmark & `EXPLAIN ANALYZE` trên PostgreSQL 17 Local

Đo trên container PostgreSQL **17.12** local (`toolnet_ads_search_test`) với **4.000** quảng cáo tổng hợp, **400** fanpage, **4.000** bản ghi provenance (sau `VACUUM ANALYZE`), đo thực tế bằng SQLAlchemy `before_cursor_execute`:

| Kịch bản (`keyword="dep nam"`) | Tổng số SQL Queries | Thời gian end-to-end (ms) | Số item trả về | Độ phức tạp query |
|---|---:|---:|---:|---|
| `page_size=20` | 6 (`set_config` + search + 4 batch hydration) | 80.34 | 20 (`has_more=True`) | `O(1)` |
| `page_size=100` | 6 (`set_config` + search + 4 batch hydration) | 57.44 | 100 | `O(1)` |

Query plan thực tế từ `EXPLAIN (ANALYZE, BUFFERS)`:
- **Truy vấn FTS chọn lọc (`keyword="xyzbrand"`, không tắt `seqscan`)**: `Execution Time: 0.823 ms`, `52` buffer hits; sử dụng `Bitmap Index Scan on ix_advertisements_search_vector`, `Bitmap Index Scan on ix_fanpages_page_name_fts`, `Index Scan using ix_advertisements_library_id`, `Bitmap Index Scan on ix_advertisements_page_id`, `Bitmap Index Scan on ix_advertisements_title_norm_trgm`, `Bitmap Index Scan on ix_fanpages_page_name_trgm`, `Index Scan using pk_advertisements`, `Index Scan using uq_advertisement_sources_advertisement_provider`, `Index Scan using uq_fanpages_platform_page_id`.
- **Truy vấn định danh (`library_id`, không tắt `seqscan`)**: `Execution Time: 1.108 ms`, `110` buffer hits; sử dụng `Index Scan using ix_advertisements_library_id` + `pk_advertisements` + `uq_advertisement_sources_advertisement_provider`.
- **Truy vấn nhiều từ phổ biến (`keyword="dep nam"`, `random_page_cost=1.1` kiểu SSD/Neon)**: `Execution Time: 5.647 ms`; sử dụng `Bitmap Index Scan on ix_advertisements_search_vector` (`201` rows) + `Bitmap Index Scan on ix_fanpages_page_name_fts` + `Index Scan using pk_advertisements` + `Index Scan using uq_advertisement_sources_advertisement_provider`.

---

## 6. Kết quả Kiểm thử & Nghiệm thu

- **Test mới thêm (`48` tests mới)**:
  - `tests/fixtures/local_search.py`
  - `tests/unit/test_local_search_contracts.py` (cấu hình, chuẩn hóa tiếng Việt NFC/NFD/`Đ-đ`/khoảng trắng, từ chối filter deferred/sort không hợp lệ, cursor roundtrip & sai query/Gateway cursor, fail-closed disabled/empty policy, tương thích `SearchQuery`/`NormalizedAd`/`ProductProfileNormalizer`).
  - `tests/unit/test_local_search_strategy_and_freshness.py` (empty/fresh/partial_stale/stale, không dùng DB read time, không promote 1 ad mới, coverage narrow scope, toàn bộ gate `LOCAL_ONLY`/`AUTO`/`REFRESH`).
  - `tests/unit/test_local_search_orchestration.py` (local đủ → 0 Gateway call; stale + live disabled → 0 call; `AUTO` 1 request mock + Mode A + re-query; lỗi Gateway `QUOTA_EXCEEDED` degrade an toàn không retry POST; `REFRESH` kiểm soát budget/live flag fail-closed).
  - `tests/integration/test_local_search_postgres.py` (PostgreSQL 17 thật: tiếng Việt có dấu/không dấu/NFC-NFD/`Đ-đ`, Fanpage/Library ID/Verified Domain, exact phrase chống cross-field & word-boundary, filter kết hợp + `unknown` ≠ `inactive`, sort & `NULLS LAST` cả hai chiều, keyset pagination có tie, source policy hết hạn/thu hồi/đa nguồn fail-closed, orchestration e2e + Collector Mode A + dedup, `statement_timeout` & rollback, benchmark 4.000 dòng & `EXPLAIN ANALYZE`).
- **Static, boundary & migration checks (sau chỉnh sửa code/test cuối)**:
  - `ruff check backend tests migrations`: **All checks passed!**
  - `mypy backend`: **Success: no issues found in 112 source files**
  - `mypy` (5 file fixture/test mới): **Success: no issues found in 5 source files**
  - Offline import & cycle check (`socket` blocked): **110/110** module `backend.app.*` import thành công trong fresh Python process riêng lẻ và theo thứ tự đảo ngược; **0 circular imports**; boundary grep checks pass (`repositories` không import `services`/`api`/`providers`; `models` không import `services`/`api`/`repositories`/`providers`; `services` không import `api`).
  - `alembic check` + `upgrade`/`downgrade`/`upgrade` trên PostgreSQL 17 local: **No new upgrade operations detected.**
  - `git diff --check`: sạch.
- **Full pytest (chạy đúng một lần cuối với PostgreSQL 17 local `toolnet_ads_search_test`)**:
  - **`738 passed, 0 skipped`** trong **61.78s** (`690` baseline + `48` test mới; giữ nguyên 1 `StarletteDeprecationWarning` có sẵn từ `fastapi.testclient`).

---

## 7. Giới hạn còn lại & Phạm vi chưa thực hiện

1. **NEON MIGRATION PENDING**: Revision `dc37bcce0f99` mới kiểm chứng trên PostgreSQL 17 local; chưa chạy trên Neon và chưa ghi dữ liệu thật lên Neon.
2. **Field-level provenance blocker**: `advertisements` chưa lưu nguồn theo từng cột; đa nguồn có nguồn hết hạn/thu hồi hiện fail-closed ở cấp quảng cáo.
3. **Live verified policies & customer quota**: `SourcePolicyRegistry` vẫn fail-closed mặc định; quota/entitlement khách hàng thực tế thuộc TASK 15–16, cleanup/retention TTL & worker thuộc TASK 06.4 (NEXT), creative clustering/analytics thuộc TASK 07–12, API routes/UI thuộc TASK 17–18.
