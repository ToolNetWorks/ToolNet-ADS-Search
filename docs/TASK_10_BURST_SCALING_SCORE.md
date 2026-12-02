# TASK 10 — Burst Index & Scaling Score

Updated: 2026-12-02 (UTC+7)<br>
Status: **DONE OFFLINE** (**NEON MIGRATION PENDING** cho Alembic revision `f8b5ec856d8c`, nối sau `de0a6b6edd30`)<br>
Baseline sau TASK 10: `822 passed, 0 skipped` (`94.57s`, PostgreSQL 17 local) | Alembic local PG 17 head: `f8b5ec856d8c` | Neon head hiện giữ nguyên: `de0a6b6edd30` | Tiến độ: **9/19** (**TASK 11 NEXT**, TASK 04 vẫn **IN PROGRESS**).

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

## 2. Kết quả kiểm thử, Migration PG 17 cục bộ & Hiệu năng

Toàn bộ kiểm thử thực hiện hoàn toàn offline với dữ liệu giả lập và PostgreSQL 17 cục bộ (`toolnet_ads_search_test`), **không chạm Neon**:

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
  - *Ghi chú minh bạch quan sát thực tế*: trước lần đạt `822 passed` nói trên, hai lần chạy full pytest trước đó đều gặp `821 passed, 1 failed` ở test sẵn có của TASK 08 ([test_domain_fanpage_postgres.py](file:///root/ToolNet-ADS-Search/tests/integration/test_domain_fanpage_postgres.py) `test_pg_fanpage_vietnamese_namesakes_url_lookup_and_no_speculation`) khi hậu tố ngẫu nhiên `uuid4().hex[:6]` (`d8d65e`, `c56413`) vô tình đẩy `pg_trgm` `similarity` giữa tên trang đối chứng `"Giày Nam Hà Nội {tag}"` và `"Cửa Hàng ĐỒ GỖ {tag}"` lên `0.30303 > 0.30` (đã xác minh `6/30` tag hex ngẫu nhiên chạm ngưỡng `0.30`; giữ nguyên test TASK 08 ngoài phạm vi TASK 10, `0` lỗi thuộc TASK 10).

---

## 3. Giới hạn & trạng thái Neon

- **NEON MIGRATION PENDING**: Migration `f8b5ec856d8c` **chưa** được chạy lên Neon PostgreSQL (`toolnet-ads-search` vẫn ở `de0a6b6edd30`). Cần task finalize Neon riêng qua `SEARCH_DIRECT_DATABASE_URL` trước khi truy vấn bảng `advertisement_scores` trên Neon.
- Chưa hiệu chuẩn trọng số heuristic trên dữ liệu chiến dịch thực tế (`weights_are_heuristic_uncalibrated=True`).
- Chưa triển khai ước tính Spend/Reach (**TASK 11**), 4 tab Winning Product Discovery hoàn chỉnh (**TASK 12**), API routes hoặc giao diện Customer/Admin (**TASK 17–18**).
