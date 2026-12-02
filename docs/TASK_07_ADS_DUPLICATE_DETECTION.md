# TASK 07 — ADS Duplicate Detection & Creative Clustering

Updated: 2026-12-02 (UTC+7)<br>
Baseline: Commit `f156f1c` | `769 passed, 0 skipped` (PostgreSQL 17 local)<br>
Status: **DONE — Neon schema verified** (Alembic revision `6b3b8659c3af` đã đồng bộ trên Neon `toolnet-ads-search`, chained sau `baf8c366387c`).<br>
Task Progression: TASK 01–03 **DONE**, TASK 04 **IN PROGRESS**, TASK 05 **DONE OFFLINE**, TASK 06 **DONE** (Neon verified `baf8c366387c`), TASK 07 **DONE — Neon schema verified** (`6b3b8659c3af`), **TASK 08 NEXT**, roadmap progress **6/19**.

---

## 1. Mục tiêu & Kiến trúc Modular Monolith

Triển khai phát hiện trùng lặp quảng cáo và phân nhóm creative trong đúng domain `analytics`, tuân thủ cấu trúc modular monolith (`API → Services → Repositories → DB`, `Guard Clauses / Early Return`, không có AI/Gateway/media download/vector DB/Redis):

- `backend/app/utils/perceptual_bands.py`: chuẩn hóa 64-bit dHash hex (`normalize_dhash64`), lọc hash suy biến độ entropy thấp (`is_low_entropy_dhash64`), kiểm tra tương thích thuật toán (`is_compatible_dhash64_algorithm`), và chia pigeonhole **7 band** (`6×9-bit + 1×10-bit`, `compute_dhash64_bands`) bảo đảm **0% false negative** cho mọi khoảng cách Hamming `<= 6` trên PostgreSQL GIN mà không phải quét toàn bảng.
- `backend/app/models/creative.py`, `backend/app/models/advertisement.py`, `backend/app/models/duplicate.py`: bổ sung `Creative.phash_bands` (GIN index `ix_creatives_phash_bands`, index tổ hợp `ix_creatives_phash_algo_media_type`), `Advertisement.duplicate_evidence_status` / `duplicate_checked_at`, và hai bảng mới `creative_groups` + `creative_group_members`.
- `backend/app/repositories/creatives.py`: tự động tính và upsert `phash_bands` khi ghi batch/upsert `creatives`.
- `backend/app/repositories/source_policy.py`: mở rộng `valid_source_row_predicate` và `advertisement_source_policy_predicate` hỗ trợ target alias (`ad_model`) để kiểm tra fail-closed đồng thời trên các thành viên sibling cùng nhóm.
- `backend/app/repositories/duplicates.py` (`DuplicateRepository`): truy vấn candidate theo index (`sha256`, `provider_creative_id` ngoài placeholder URL, `phash_bands && ...` qua GIN, `group_id` hiện hữu, FTS bounded), hòa giải idempotent/merge/split dưới `pg_advisory_xact_lock(700107)` và `FOR UPDATE` theo thứ tự xác định, cập nhật hoặc xóa nhóm dưới 2 thành viên (`refresh_or_prune_groups`, `purge_ads_from_groups`), và đọc/phân trang keyset có lọc `SourcePolicyRegistry`.
- `backend/app/repositories/retention.py`: gọi `DuplicateRepository.purge_ads_from_groups` trước khi xóa quảng cáo hết hạn/thu hồi hoặc quarantine mixed-source.
- `backend/app/services/analytics/duplicate/`:
  - `exceptions.py`: `DuplicateDetectionError`, `DuplicateInputError`, `DuplicateGroupNotFoundError`.
  - `schemas.py`: contract `ALGORITHM_VERSION = "creative-dup-v1.0"`, `DuplicateDetectionConfig`, `AdvertisementDuplicateSubject` (`library_id` giữ nghiêm ngặt dạng string), `PairwiseDuplicateComparison`, `CreativeGroupSnapshot`, `DuplicateGroupStatistics`, `DuplicateAnalysisBatchResult`, `DuplicateGroupListPage`.
  - `fingerprint.py`: `normalize_sha256`, `validate_creative_fingerprint`, bỏ qua placeholder `provider_creative_id` dẫn xuất từ URL của Collector (`media:<40-hex>`), kiểm tra tương thích thuật toán và media type.
  - `similarity.py`: phân tách rõ `SAME_ADVERTISEMENT`, `EXACT_CREATIVE`, `NEAR_DUPLICATE_CREATIVE`, `SIMILAR_AD_CONTENT`, `INSUFFICIENT_EVIDENCE`, `NOT_DUPLICATE`; xử lý quy tắc video (SHA-256 → `EXACT_CREATIVE`; frame hash → `NEAR_DUPLICATE_CREATIVE` từng phần; chỉ duration/thumbnail hoặc thiếu hash → `INSUFFICIENT_EVIDENCE`), strip boilerplate/CTA tiếng Việt & tiếng Anh (`strip_generic_cta_and_boilerplate`) với chặn xung đột tiêu đề khác sản phẩm (`CAPTION_TEMPLATE_ONLY_TITLE_CONFLICT`).
  - `clustering.py`: phân nhóm 4 pha (SHA-256 clique → `provider_creative_id` clique → anti-transitive 7-band complete-linkage diameter-bounded dHash64 → anti-transitive text fallback `SIMILAR_AD_CONTENT`), trả về thống kê theo identity thực tế và không tạo `0` giả khi `INSUFFICIENT_EVIDENCE`.
  - `service.py`: `DuplicateDetectionService` (`compare_ads`, `cluster_candidates`, `analyze_advertisement_batch`, `get_group`, `list_groups`).

---

## 2. Tích hợp Local-first Search & Cấu hình

- Mở rộng `backend/app/services/search/local_schemas.py`, `pagination.py`, `local.py` và `backend/app/repositories/ad_search.py`:
  - Hỗ trợ filter mới: `duplicate_count_min`, `duplicate_count_max`, `similar_creative_count_min`, `similar_creative_count_max`, `creative_group_id`. (Các metric của TASK 08–11 gồm `scaling_score_*`, `estimated_spend_*`, `estimated_reach_*`, `burst_index_*` vẫn bị từ chối rõ ràng bởi `UnsupportedFilterError`.)
  - Hỗ trợ sort mới: `duplicate_count`, `similar_creative_count` với `NULLS LAST` cả hai chiều `asc`/`desc` và keyset cursor `local.v1`.
  - Áp dụng fail-closed `SourcePolicyRegistry` lên các thành viên sibling trong cùng nhóm khi đếm `duplicate_count` và `similar_creative_count`; chỉ join bảng nhóm khi truy vấn lọc/sort theo duplicate, giữ nguyên chi phí đường tìm kiếm thường bằng một truy vấn phụ chỉ nạp trạng thái `clustered` trên trang kết quả.
  - Trả về `NULL` (không bịa `0`) khi quảng cáo có `duplicate_evidence_status` là `NULL` hoặc `insufficient_evidence`.
- Thêm 3 cấu hình trong `backend/app/core/config.py` và `.env.example`:
  - `DUPLICATE_DHASH_MAX_DISTANCE=6`
  - `DUPLICATE_CONTENT_SIMILARITY_THRESHOLD=75.0`
  - `DUPLICATE_CANDIDATE_LIMIT=200`

---

## 3. Database Migration (`6b3b8659c3af`) & Nghiệm thu Neon

- File: `migrations/versions/6b3b8659c3af_add_creative_duplicate_groups_phash_.py` (`down_revision = 'baf8c366387c'`).
- Đã kiểm chứng chu kỳ đầy đủ trên PostgreSQL 17 local (`toolnet_ads_search_test`): `alembic upgrade head` → `alembic check` → `alembic downgrade baf8c366387c` → `alembic upgrade head` → `alembic check` (`No new upgrade operations detected.`, head `6b3b8659c3af`).
- **Đồng bộ & Xác minh Neon (`toolnet-ads-search`, PostgreSQL `17.12`)**:
  - Xác minh trước migration: cả `SEARCH_DATABASE_URL` (pooled `-pooler`) và `SEARCH_DIRECT_DATABASE_URL` (direct) trỏ đúng Neon database **`toolnet-ads-search`**, `schema = public`, `transaction_read_only = off`, `alembic_version = baf8c366387c`, 9 bảng ứng dụng có `0` bản ghi.
  - Thực thi qua direct endpoint: `alembic current` (`baf8c366387c`) → `alembic heads` (`6b3b8659c3af (head)`) → `alembic upgrade head` (`baf8c366387c -> 6b3b8659c3af`) → `alembic current` (**`6b3b8659c3af (head)`**) → `alembic check` (**`No new upgrade operations detected.`**).
  - Xác minh catalog qua pooled endpoint (`SEARCH_DATABASE_URL`):
    - Hai bảng mới `creative_groups` (22 cột) và `creative_group_members` (13 cột) tồn tại hợp lệ.
    - `creatives.phash_bands` (`ARRAY` / `_int4`), `advertisements.duplicate_evidence_status` (`varchar`), `advertisements.duplicate_checked_at` (`timestamptz`) đầy đủ.
    - GIN index `ix_creatives_phash_bands` (`USING gin (phash_bands) WHERE (phash_bands IS NOT NULL)`), index `ix_creatives_phash_algo_media_type` (`btree` trên `(perceptual_hash_algorithm, media_type) WHERE (perceptual_hash IS NOT NULL)`), và `ix_advertisements_duplicate_status` có mặt và hợp lệ; tổng **65 valid indexes** (`indisvalid = True`, `indisready = True`) và **108 validated constraints** (`11` PK, `12` FK, `13` UNIQUE, `72` CHECK, `convalidated = True`).
  - **Smoke test chỉ đọc qua pooled URL** (không insert dữ liệu giả, 0 AI/Gateway calls, thử nghiệm cả `SourcePolicyRegistry` rỗng mặc định và policy read-only trong bộ nhớ):
    - `DuplicateDetectionService`: `list_groups(...)` trả `items=[]`, `returned_count=0`, `has_more=False`, `next_cursor=None`; `analyze_advertisement_batch(...)` trên DB rỗng trả `analyzed_ad_count=0`, `groups_persisted=0`; `get_group(...)` trả `DuplicateGroupNotFoundError`.
    - `LocalSearchService` (`local_only`): filter `duplicate_count_min`/`max`, `similar_creative_count_min`, `creative_group_id` và sort `duplicate_count`/`similar_creative_count` (`asc` & `desc`) đều trả `items=[]`, `returned_count=0`, `has_more=False`, `data_source="local"`, `upstream_attempted=False`, `gateway_requests_made=0`.
    - Sau smoke test, toàn bộ 11 bảng ứng dụng trên Neon giữ nguyên **`0` bản ghi** và toàn bộ 6 cờ live/collector/sync/cleanup giữ nguyên **`false`**.

---

## 4. Kiểm thử, Benchmark PG17 & Kết quả Nghiệm thu

- Bộ test mới/cập nhật:
  - `tests/unit/test_duplicate_detection.py`: kiểm chứng offline bảo toàn identity đa provider và `library_id` dạng string, từ chối khớp URL/Fanpage/domain/metadata/placeholder `media:<40-hex>`, scope `provider_creative_id` và contradiction guard, `dHash64` (resize, chỉnh nhẹ, khác thuật toán, solid-color entropy thấp, lệch aspect ratio, hash lỗi), video SHA-256 vs frame vs thiếu fingerprint, bỏ boilerplate tiếng Việt có chặn xung đột sản phẩm, anti-transitive `A~B, B~C, dist(A,C)>6` và thống kê không tạo `0` giả.
  - `tests/unit/test_local_search_contracts.py`: cập nhật phạm vi `duplicate_count_*`/`similar_creative_count_*`/`creative_group_id` và giữ `UnsupportedFilterError` cho TASK 08–11.
  - `tests/integration/test_duplicate_postgres.py`: kiểm chứng trên PostgreSQL 17 local cho Collector + identity, `phash_bands` GIN + SHA-256, idempotency/merge/split, xử lý đồng thời `asyncio.gather`, tìm kiếm local (lọc, sắp xếp `NULLS LAST`, phân trang `local.v1`, thu hồi nguồn, retention cleanup) với 0 Gateway call.
- **Benchmark PostgreSQL 17 (360 quảng cáo/creative tổng hợp)**:
  - `EXPLAIN (ANALYZE, FORMAT TEXT)` xác nhận dùng `ix_creatives_phash_bands` (GIN) và `ix_creatives_sha256`.
  - `analyze_advertisement_batch(8 targets)` trên tập 360 quảng cáo: `pool_size=18`, `comparisons=25` (thay vì `64.620` phép so sánh toàn bảng), `sql_queries=33`, `elapsed_ms=166.44`.
- Kết quả kiểm tra cuối cùng (tất cả nguồn offline/local PG17):
  - **Ruff** (`backend tests migrations`): `All checks passed!` (0 lỗi).
  - **Mypy** (`backend` + 3 file test TASK 07, `--follow-imports=silent`): `Success: no issues found in 140 source files`.
  - **Offline isolated + fresh-process reverse import & `create_app()` smoke check** (`socket` blocked): `136` module `backend.app.*` pass, 0 circular dependency.
  - **AST import boundary check**: `0` vi phạm across `models`, `repositories`, `providers`, `services`, `workers`.
  - **Alembic check** trên PostgreSQL 17 local: `No new upgrade operations detected.` (`6b3b8659c3af (head)`).
  - **Final full pytest suite** trên PostgreSQL 17 local: **`769 passed, 0 skipped`** trong **70.18s** (giữ 1 `StarletteDeprecationWarning` hiện hữu).

---

## 5. Giới hạn còn lại

- Chưa có dữ liệu quảng cáo live từ provider hoặc hiệu chuẩn ngưỡng heuristic (`dhash_max_distance=6`, `content_similarity_threshold=75.0`) trên tập quảng cáo production thật.
- Do bảng `advertisements` chưa có provenance theo từng cột, khi quảng cáo đa nguồn có nguồn hết hạn/thu hồi, cơ chế fail-closed vẫn ẩn toàn bộ quảng cáo khỏi Local Search và nhóm duplicate hiển thị.
- Các cờ kích hoạt live/collector/sync/cleanup giữ nguyên `false` mặc định; chưa bật worker daemon, cron hoặc API HTTP routes công khai.

---

## 6. Ghi nhận riêng: AI Vision Smoke Test (do người dùng thực hiện)

- Endpoint: `https://api.toolnet.tech/v1` | Combo: `toolnet-ads-search` | Model: `nemotron-3.5-super-vl-free`
- Kết quả: `HTTP 200`, multi-image `3/3 PASS`, `JSON PASS`, latency `32.5s` (không lưu API Key).
- Giới hạn: chưa nghiệm thu nhận diện sản phẩm thật và failover (không làm thay đổi trạng thái TASK 03 `DONE offline` hay TASK 04 `IN PROGRESS`).
