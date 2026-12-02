# TASK 10 — Burst Index & Scaling Score

Updated: 2026-12-02 (UTC+7)<br>
Status: **DONE — Neon schema verified** (baseline code `be352ed`; Alembic revision `f8b5ec856d8c` đã đồng bộ & xác minh trên Neon `toolnet-ads-search`, nối sau `de0a6b6edd30`)<br>
Baseline sau TASK 10: `822 passed, 0 skipped` (`94.57s`, PostgreSQL 17 local; không chạy lại toàn bộ suite khi finalize) | Finalize: **42 tests liên quan passed**, test flaky **10/10 lần passed** bổ sung | Alembic local PG 17 & Neon head: `f8b5ec856d8c` | Tiến độ: **9/19** (**TASK 11 NEXT**, TASK 04 vẫn **IN PROGRESS**).

---

## 1. Kiến trúc & các module đã triển khai

Tuân thủ Modular Monolith (`API → Services → Repositories → DB`), `Guard Clauses / Early Return`, tận dụng dữ liệu & dịch vụ hiện có (`FanpageAnalyzerService`, `DomainAnalyzerService`, `DuplicateDetectionService`, `AdGrowthHistoryService`, `SourcePolicyRegistry` và snapshot bất biến TASK 09), không viết lại lịch sử hay duplicate detection, không gọi Gateway/AI/ToolzerHub/RapidAPI, không ước tính spend/reach (giữ deferred cho TASK 11), và chưa mở route/UI:

1. **Exceptions & Scoring Package (`backend/app/services/analytics/`)**:
   - [exceptions.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/exceptions.py) & [scoring/exceptions.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/scoring/exceptions.py): bổ sung `ScoringError`, `InvalidScoringQueryError`, `ScoringTargetNotFoundError`.
   - [scoring/schemas.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/scoring/schemas.py):
     - Phiên bản xác định: `SCORING_ALGORITHM_VERSION = "scoring-v1.0"`, `BURST_ALGORITHM_VERSION = "burst-index-v1.0"`, `SCALING_ALGORITHM_VERSION = "scaling-score-v1.0"`, `SCORING_CONFIG_VERSION = "heuristic-v1.0"`, `weights_are_heuristic_uncalibrated = True`.
     - Trọng số **Burst Index** (`BurstIndexWeights`, tổng đúng `1.0`): `active_ads_growth=0.35`, `newly_launched_ads=0.25`, `creative_group_expansion=0.20`, `launch_velocity=0.15`, `history_completeness=0.05`.
     - Trọng số **Scaling Score** (`ScalingScoreWeights`, tổng đúng `1.0`): `verified_running_duration=0.10` (chặn ngưỡng 10% để chỉ chạy lâu không thể tự đạt điểm cao), `confirmed_active_status=0.10`, `observed_creative_cluster=0.25`, `creative_group_evolution=0.20`, `active_ads_growth=0.20`, `snapshot_consistency=0.08`, `data_coverage=0.07`.
     - Giới hạn outlier log-saturation (`ScoringAlgorithmConfig`): `active_growth_rate_cap=3.0`, `cluster_expansion_rate_cap=2.0`, `newly_launched_count_cap=10`, `launch_velocity_daily_cap=2.0`, `running_days_saturation_cap=30`, `cluster_size_saturation_cap=8`, `max_staleness_hours=72`, ngưỡng chuẩn bị tab Discovery (`ready_to_scale_min_score=60.0`, `weekly_breakout_min_score=60.0`).
     - Hợp đồng đầu ra giải thích được: `AdScoringResult`, `ScoreComponent`, `EvidenceReference`, `ScoringDataCoverage`, `TabEligibilityAssessment`, `BatchScoringResult`, `EntityScoringSummary`, cùng `DEFAULT_SCORING_LIMITATIONS`.
   - [scoring/eligibility.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/scoring/eligibility.py):
     - Cổng fail-closed 7 lớp (`evaluate_scoring_eligibility`, `are_observation_scopes_compatible`) phân biệt rõ 5 trạng thái `COMPUTED`, `INSUFFICIENT_DATA`, `STALE_DATA`, `INCOMPATIBLE_SCOPE`, `INVALID_BASELINE`; tuyệt đối không thay thiếu dữ liệu/baseline bằng `0` giả và tách biệt điểm hợp lệ `0.0` khỏi `None`.
     - `evaluate_future_tab_eligibility` chuẩn bị readiness cho TASK 12 (`ready_to_scale_eligible`, `weekly_breakout_eligible`).
   - [scoring/calculator.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/scoring/calculator.py):
     - `calculate_ad_scores` thuần xác định; chuẩn hóa phi tuyến `_log_saturate_ratio` có cờ `outlier_capped`; **không bao giờ dùng số lần quét/thu thập làm tín hiệu tăng trưởng**, không khẳng định Ad Set/Campaign/budget/spend/ROAS thật, không nội suy ngày thiếu, không rò rỉ dữ liệu tương lai ngoài `report_cutoff`.
   - [scoring/service.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/scoring/service.py) & [scoring/\_\_init\_\_.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/scoring/__init__.py) & [analytics/\_\_init\_\_.py](file:///root/ToolNet-ADS-Search/backend/app/services/analytics/__init__.py):
     - `AdScoringService`: `score_advertisement`, `get_persisted_advertisement_score`, `score_advertisement_batch`, `score_fanpage_ads`, `score_domain_ads`, `score_creative_group_ads`, `invalidate_scores_for_revocation`.

2. **Persistence, Migration & Retention (`backend/app/models/`, `backend/app/repositories/`, `migrations/`)**:
   - [models/scoring.py](file:///root/ToolNet-ADS-Search/backend/app/models/scoring.py) & [models/\_\_init\_\_.py](file:///root/ToolNet-ADS-Search/backend/app/models/__init__.py) & [migrations/env.py](file:///root/ToolNet-ADS-Search/migrations/env.py): bảng `advertisement_scores` (`AdvertisementScore`), unique constraint `ad_algo_config` trên `(advertisement_id, algorithm_version, config_version)`, 6 check constraint (`valid_scoring_status`, `valid_burst_range`, `valid_scaling_range`, `computed_requires_scores`, `window_order`, `valid_context_kind`), 8 index (gồm partial indexes `ix_advertisement_scores_burst_index`, `ix_advertisement_scores_scaling_score`, `ix_advertisement_scores_ready_to_scale`, `ix_advertisement_scores_weekly_breakout`, `ix_advertisement_scores_expires_at` và GIN `ix_advertisement_scores_providers_gin`), lưu `evaluated_providers` và `score_expires_at`.
   - Migration: [f8b5ec856d8c_add_advertisement_scores_for_burst_and_.py](file:///root/ToolNet-ADS-Search/migrations/versions/f8b5ec856d8c_add_advertisement_scores_for_burst_and_.py) (`down_revision = 'de0a6b6edd30'`).
   - [repositories/scoring.py](file:///root/ToolNet-ADS-Search/backend/app/repositories/scoring.py) & [repositories/\_\_init\_\_.py](file:///root/ToolNet-ADS-Search/backend/app/repositories/__init__.py): lớp `ScoringRepository` tách hoàn toàn khỏi `services/`, tải batch O(1) snapshot & cụm creative theo điểm thời gian (kể cả kiểm tra `seen_in_baseline` khi chưa có `creative_group_snapshots` ở baseline để tránh phồng giả cho quảng cáo suy giảm lần đầu chạy cluster), upsert idempotent, truy vấn authorized fail-closed theo `evaluated_providers` JSONB `<@` & `score_expires_at`.
   - [repositories/retention.py](file:///root/ToolNet-ADS-Search/backend/app/repositories/retention.py) & [services/collector/retention.py](file:///root/ToolNet-ADS-Search/backend/app/services/collector/retention.py): vô hiệu hóa (`is_valid = False`) điểm của nguồn trộn/hết hạn/thu hồi hoặc cùng nhóm creative bị xóa (`scores_invalidated` trong `RetentionReport`).

3. **Tích hợp Local-First Search (`backend/app/services/search/`, `backend/app/repositories/ad_search.py`)**:
   - [local_schemas.py](file:///root/ToolNet-ADS-Search/backend/app/services/search/local_schemas.py), [pagination.py](file:///root/ToolNet-ADS-Search/backend/app/services/search/pagination.py), [local.py](file:///root/ToolNet-ADS-Search/backend/app/services/search/local.py), [ad_search.py](file:///root/ToolNet-ADS-Search/backend/app/repositories/ad_search.py):
     - Mở khóa filter `burst_index_min`, `burst_index_max`, `scaling_score_min`, `scaling_score_max` và `sort_by = "burst_index" | "scaling_score"` (`NULLS LAST`, keyset cursor `local.v1` chính xác tới `Numeric(7, 4)`).
     - Áp dụng fail-closed guard theo `evaluated_providers` (cast JSONB tương thích `literal_binds=True`), `is_valid IS TRUE`, và `score_expires_at > evaluated_at` ngay trong SQL `LEFT OUTER JOIN`, giữ nguyên **6 truy vấn SQL O(1)** cho tìm kiếm thông thường.
     - Vẫn giữ explicit `DeferredFilterError` cho `estimated_spend_*` & `estimated_reach_*` (TASK 11) và các tab Discovery chưa triển khai (`ready_to_scale` / `weekly_breakout`, TASK 12).

---

## 2. Baseline `be352ed` — kiểm thử, Migration PG 17 cục bộ & Hiệu năng

Các kết quả triển khai trước finalize dưới đây dùng fixture offline và PostgreSQL 17 cục bộ (`toolnet_ads_search_test`), **chưa chạm Neon** tại baseline `be352ed`:

- **Alembic local PG 17**: `alembic current` → `f8b5ec856d8c (head)`; `alembic heads` → `f8b5ec856d8c (head)`; vòng lặp `upgrade → check → downgrade de0a6b6edd30 → upgrade → check` đạt **`No new upgrade operations detected.`**
- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent backend tests/unit/test_scoring_logic.py tests/integration/test_scoring_postgres.py tests/unit/test_local_search_contracts.py`): `Success: no issues found in 169 source files`
- **Offline `create_app()` + import & AST boundary check** (chặn socket mạng ngoài): `STATIC_BOUNDARY_AND_APP_STARTUP_OK 165` (`0` vi phạm `models`/`repositories`/`providers`)
- **Test có mục tiêu TASK 10 + Search contracts** (38 tests trong [test_scoring_logic.py](file:///root/ToolNet-ADS-Search/tests/unit/test_scoring_logic.py), [test_scoring_postgres.py](file:///root/ToolNet-ADS-Search/tests/integration/test_scoring_postgres.py), [test_local_search_contracts.py](file:///root/ToolNet-ADS-Search/tests/unit/test_local_search_contracts.py)): **`38 passed in 10.06s`** (`0 skipped`)
  - Benchmark PG 17 cục bộ (`test_pg_scoring_benchmark_and_explain_indexes`, 100 ads × 5 ngày quan sát + `EXPLAIN (ANALYZE, BUFFERS)`):
    - `BENCHMARK_TASK10_PG17 batch_ads=100 batch_queries=9 batch_ms=487.63`
    - Xác nhận kế hoạch thực thi sử dụng `advertisement_scores` partial index khi lọc/sort `burst_index`.
- **Full Pytest Suite trên PG 17 cục bộ** (`TASK_06_1_TEST_DATABASE_URL=... .venv/bin/pytest -q`):
  - Lần chạy cuối cùng (sau khi hoàn tất toàn bộ sửa mã & test): **`822 passed, 1 warning in 94.57s (0:01:34)`**, **`0 skipped`** (giữ 1 `StarletteDeprecationWarning` sẵn có).
  - *Lịch sử flaky trước finalize*: trước lần đạt `822 passed` nói trên, hai lần chạy full pytest trước đó đều gặp `821 passed, 1 failed` ở test sẵn có của TASK 08 ([test_domain_fanpage_postgres.py](file:///root/ToolNet-ADS-Search/tests/integration/test_domain_fanpage_postgres.py) `test_pg_fanpage_vietnamese_namesakes_url_lookup_and_no_speculation`) khi hậu tố ngẫu nhiên `uuid4().hex[:6]` (`d8d65e`, `c56413`) vô tình đẩy `pg_trgm` `similarity` giữa tên trang đối chứng `"Giày Nam Hà Nội {tag}"` và `"Cửa Hàng ĐỒ GỖ {tag}"` lên `0.30303 > 0.30` (đã xác minh `6/30` tag hex ngẫu nhiên chạm ngưỡng `0.30`). Test khi đó được giữ nguyên; bản finalize dưới đây đã sửa fixture, không thay thuật toán production.

---

## 3. Finalize — sửa flaky test TASK 08

- Tên fixture và truy vấn cố định: hai Fanpage trùng tên `Cửa Hàng ĐỒ GỖ`, Fanpage đối chứng `Giày Nam Hà Nội`, truy vấn không dấu `cua hang do go`. Hậu tố ngẫu nhiên chỉ còn trong ID/URL, không tham gia văn bản tìm kiếm.
- Fixture riêng `pg_namesake_ctx` tái sử dụng engine/cleanup hiện có, mở một transaction ngoài và dùng `join_transaction_mode="create_savepoint"` cho các session của service. Commit của service chỉ kết thúc savepoint; cuối test rollback transaction ngoài. Tên cố định không bị commit vào DB hoặc lẫn giữa các lần chạy song song; vẫn giữ ID/URL riêng và các assertion phân trang, namesake, leading zeros, thống kê, URL lookup và không suy đoán.
- PostgreSQL 17 local xác nhận `similarity('giay nam ha noi', 'cua hang do go') = 0.11111111`; hai cặp có hậu tố cũ `d8d65e`/`c56413` đều bằng `0.30303031`. Giữ nguyên ngưỡng production `0.30`, thuật toán và toàn bộ source/migration.
- Kiểm thử liên quan duy nhất khi finalize:
  - `.venv/bin/pytest -q tests/integration/test_domain_fanpage_postgres.py tests/unit/test_scoring_logic.py tests/integration/test_scoring_postgres.py tests/unit/test_local_search_contracts.py` với `TASK_06_1_TEST_DATABASE_URL` là DB loopback riêng: **`42 passed in 12.39s`, `0 skipped`**.
  - Chạy riêng test vừa sửa thêm **10 lần**, tối đa **2 tiến trình song song**: **10/10 passed**; `fanpages` và `advertisements` local đều `0` bản ghi trước/sau, xác nhận rollback không để lại fixture.
  - Ruff và Mypy scoped trên `tests/integration/test_domain_fanpage_postgres.py`: pass (`1 source file`; Mypy giữ các note về hàm test chưa có annotation).
  - Không chạy lại toàn bộ `822` test; đây là baseline đã có ở `be352ed`, không phải kết quả mới của finalize.
- Kiểm tra phạm vi và hygiene: chỉ 1 file fixture/test cùng 3 tài liệu thay đổi; `git diff --check` sạch, secret/runtime-artifact scan **0 findings / 4 files**, giữ nguyên mọi assertion hiện có, 19 TASK và toàn bộ yêu cầu v0.3. Không sửa source, migration hoặc cấu hình.

## 4. Nghiệm thu Neon Database (`f8b5ec856d8c`)

- **Preflight**: `SEARCH_DATABASE_URL` dùng pooled endpoint `-pooler`, `SEARCH_DIRECT_DATABASE_URL` dùng direct endpoint; host sau khi bỏ `-pooler` trùng nhau, database và role cấu hình trùng nhau. Kết nối thật trên cả hai endpoint xác nhận **`toolnet-ads-search`**, schema `public`, PostgreSQL **`17.12 (82f091e)`**, role khớp cấu hình, revision ban đầu `de0a6b6edd30`, `0` quảng cáo. Không ghi connection string hoặc credential vào báo cáo.
- **Migration qua `SEARCH_DIRECT_DATABASE_URL`**, theo đúng thứ tự:
  - `alembic current` → `de0a6b6edd30`
  - `alembic heads` → `f8b5ec856d8c (head)`
  - `alembic upgrade head` → `de0a6b6edd30 -> f8b5ec856d8c`
  - `alembic current` → **`f8b5ec856d8c (head)`**
  - `alembic check` → **`No new upgrade operations detected.`**
- **Catalog qua pooled URL**:
  - `advertisement_scores`: đủ **31 cột**, tên và nullability khớp model; `burst_index`/`scaling_score` là nullable `numeric(7,4)`, `evaluated_providers` là non-null `jsonb`.
  - Unique **`uq_advertisement_scores_ad_algo_config`** trên `(advertisement_id, algorithm_version, config_version)`; PK `id`; FK `advertisement_id → advertisements.id ON DELETE CASCADE`.
  - Đủ **6 CHECK validated**: `computed_requires_scores`, `valid_burst_range`, `valid_scaling_range`, `valid_scoring_status`, `window_order`, `valid_context_kind`. Kiểm tra định nghĩa bao gồm miền `0..100`, trạng thái/nullable score và thứ tự cửa sổ.
  - Đủ **8 index khai báo** và **2 index backing PK/UNIQUE**, tất cả `indisvalid = true`, `indisready = true`. Partial B-tree `ix_advertisement_scores_burst_index`/`ix_advertisement_scores_scaling_score` có `(algorithm_version, config_version, score DESC, advertisement_id)` cùng điều kiện score non-null và `is_valid IS TRUE`; các partial index `ready_to_scale`, `weekly_breakout`, `expires_at` cũng tồn tại. **`ix_advertisement_scores_providers_gin`** dùng GIN trên `evaluated_providers`.
  - Expiry/invalidation có đủ `score_expires_at` (`timestamptz`), `is_valid` (non-null boolean, default `true`), `invalidation_reason` (`varchar`), `invalidated_at` (`timestamptz`) và nullability đúng model.
  - Toàn schema `public` tại thời điểm kiểm tra: **100 valid/ready indexes**, **159 validated constraints** (`104` CHECK, `20` FK, `19` UNIQUE, `16` PK); số tổng này **bao gồm `alembic_version`**. Không có invalid index hoặc unvalidated constraint.
- **Smoke test chỉ đọc qua pooled URL**: mỗi session thực thi `SET TRANSACTION READ ONLY` và xác nhận `transaction_read_only = on`; chặn SQL ghi ở client, dùng `persist=False`/`recompute_if_missing=False`.
  - Thử cả `SourcePolicyRegistry()` rỗng mặc định và policy **chỉ trong bộ nhớ phục vụ smoke read-only**, không thay policy production hoặc cấp quyền thu thập live. Policy trong bộ nhớ thực thi SQL thật trên Neon thay vì chỉ đi qua nhánh trả sớm fail-closed.
  - `AdScoringService.score_advertisement_batch` trả `results=[]`, `evaluated_count=0`, `computed_count=0`, `ineligible_count=0`, `persisted_count=0`. `score_advertisement` và `get_persisted_advertisement_score` với ID không tồn tại trả `ScoringTargetNotFoundError`, không bịa score.
  - `LocalSearchService`: **16 biến thể mỗi policy / 32 lượt gọi** — không filter, từng min/max độc lập, từng khoảng, kết hợp cả bốn filter `burst_index_min/max` + `scaling_score_min/max`, sort `burst_index`/`scaling_score` cả `asc`/`desc` với và không có khoảng lọc. Tất cả trả rỗng hợp lệ, `returned_count=0`, `has_more=False`, `next_cursor=None`, freshness/coverage `empty`, `upstream_attempted=False`, `gateway_requests_made=0`.
  - Toàn bộ **17 bảng ứng dụng** (không tính `alembic_version`) giữ **`0` bản ghi trước/sau**, gồm `advertisement_scores`; revision giữ `f8b5ec856d8c`. Cả **12 cờ live/source/collector/sync/cleanup/vision/video-url** giữ nguyên `False`.

## 5. Giới hạn còn lại

- Neon schema đã nghiệm thu; chưa có dữ liệu thu thập live để hiệu chuẩn hoặc kiểm chứng score trên dữ liệu thực. Không reset/downgrade Neon, không insert ADS/score giả, không gọi AI/ADS API, không bật live và không dùng credit.
- Chưa hiệu chuẩn trọng số heuristic trên dữ liệu chiến dịch thực tế (`weights_are_heuristic_uncalibrated=True`).
- Chưa triển khai ước tính Spend/Reach (**TASK 11**), 4 tab Winning Product Discovery hoàn chỉnh (**TASK 12**), API routes hoặc giao diện Customer/Admin (**TASK 17–18**).
- **TASK 10 DONE — Neon schema verified; TASK 11 NEXT; TASK 04 vẫn IN PROGRESS; tiến độ 9/19.** Không triển khai TASK 11 trong lần finalize này.
