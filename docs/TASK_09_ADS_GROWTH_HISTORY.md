# TASK 09 — ADS Tracking & Growth History

Updated: 2026-12-02 (UTC+7)<br>
Status: **DONE — Neon schema verified** (commit code `90e2213`; Alembic revision `de0a6b6edd30` đã đồng bộ & xác minh trên Neon `toolnet-ads-search`, chained sau `6b3b8659c3af`)<br>
Baseline: Commit `90e2213` | `812 passed, 0 skipped` (PostgreSQL 17 local) | Alembic head: `de0a6b6edd30` | Tiến độ: **8/19** (**TASK 10 NEXT**, TASK 04 vẫn **IN PROGRESS**).

---

## 1. Kiến trúc & các module đã triển khai

Tuân thủ Modular Monolith (`API → Services → Repositories → DB`, `Guard Clauses / Early Return`, không viết lại Collector hoặc Duplicate Detection, không dùng AI/Gateway/Redis/TimescaleDB/worker ngầm/cron):

1. **Models & Schema (`backend/app/models/`, `migrations/versions/`)**:
   - `backend/app/models/observation.py`: bổ sung `is_verified_observation`, `last_confirmed_at`, `confirmation_count`, `creative_count`, các check constraint hợp lệ và index `(advertisement_id, observed_at DESC)` cùng partial verified index `ix_advertisement_observations_verified_observed`.
   - `backend/app/models/history.py`: bổ sung các bảng snapshot bất biến theo thời điểm quan sát:
     - `AdTrackingSnapshot` (`ad_tracking_snapshots`): unique theo `(advertisement_id, provider, snapshot_date, state_fingerprint)`, ghi nhận `observed_at`, `last_confirmed_at`, `confirmation_count`, `source_updated_at`, `status`, `start_date`, `end_date`, `creative_count`, `creative_signature`, `observed_scope`, `data_quality`, cùng 5 index thời gian/thực thể.
     - `ad_snapshot_domains`: liên kết snapshot quảng cáo với domain đã xác minh (`domain_verification_status = 'verified'`, FK composite tới `domains`).
     - `FanpageTrackingSnapshot` (`fanpage_tracking_snapshots`): snapshot metadata Fanpage theo từng `provider`, `snapshot_date`, `metadata_fingerprint`.
     - `CreativeGroupSnapshotRecord` (`creative_group_snapshots`) & `CreativeGroupSnapshotMember` (`creative_group_snapshot_members`): snapshot bất biến nhóm creative và từng thành viên tại thời điểm quan sát, **tách khỏi vòng đời xóa/merge/split của bảng hiện hành `creative_groups`**.
   - Migration `migrations/versions/de0a6b6edd30_add_ad_tracking_and_growth_history_.py` (`down_revision = '6b3b8659c3af'`).

2. **Repository & Retention (`backend/app/repositories/`)**:
   - `history.py` (`HistoryRepository`): batch upsert idempotent có sắp xếp xác định, giữ nguyên `ON CONFLICT DO UPDATE` chỉ tiến `last_confirmed_at`/`confirmation_count` khi tái xác nhận ở mốc mới (không tạo dòng dư thừa trong ngày, không phá idempotency), và truy vấn time-range có index + lọc `advertisement_source_policy_predicate` fail-closed.
   - `observations.py` (`AdvertisementObservationRepository`): lưu `is_verified_observation`, `last_confirmed_at`, `confirmation_count`, `creative_count`.
   - `retention.py` (`RetentionRepository`) & `services/collector/retention.py`: dọn `AdTrackingSnapshot` cho nguồn trộn/hết hạn, dọn `FanpageTrackingSnapshot` của provider bị thu hồi/hết quyền, và prune `CreativeGroupSnapshotRecord` còn dưới `2` thành viên.

3. **Tích hợp Collector & Duplicate Detection (`backend/app/services/`)**:
   - `collector/provenance.py`, `collector/deduplication.py`, `collector/ingestion.py`: tái sử dụng `BatchIngestionCoordinator` ghi `AdTrackingSnapshot`, `ad_snapshot_domains` và `FanpageTrackingSnapshot` theo batch trong cùng transaction DB hiện hữu; bỏ qua hoàn toàn `cache_state in {"hit", "stale"}` hoặc `allow_last_seen_advance = False`.
   - `analytics/duplicate/service.py`: ghi snapshot nhóm creative theo batch qua `HistoryRepository` ngay sau `persist_reconciliation` trong cùng transaction, giữ bất biến lịch sử các ngày trước khi nhóm merge hoặc split.

4. **History, Running Duration & Growth Service (`backend/app/services/analytics/history/`)**:
   - `exceptions.py`: `HistoryError`, `InvalidHistoryQueryError`, `HistoryTargetNotFoundError`.
   - `schemas.py`: contract chuẩn bị cho API/frontend (`AdvertisementHistory`, `CreativeGroupHistory`, `FanpageHistory`, `DomainHistory`, `GrowthOverview`, `DailyTimelinePoint`, `PeriodComparison`, `MetricDelta`, `RunningDurationAssessment`, `DataCoverage`, `HistoryProvenanceMetadata`) — không chứa Burst Index hoặc Scaling Score.
   - `duration.py`: tính số ngày chạy chuẩn UTC/IANA timezone (`active` tới ngày chốt báo cáo, `inactive` tới `end_date` đã xác minh và `null` nếu thiếu `end_date`, `paused` đặt `running_days=None` không khẳng định chạy liên tục, `unknown`/thiếu `start_date`/tương lai/ngược ngày trả `None`); tách biệt `calendar_span_days` khỏi `confirmed_active_days`.
   - `growth.py`: hỗ trợ cửa sổ `5d`, `7d`, `14d`, `30d`, `custom` (giới hạn `<= 90` ngày), thống kê đầy đủ metric không đếm trùng qua nhiều ngày, không nội suy ngày thiếu dữ liệu, trả `percentage_change = None` khi baseline `<= 0` hoặc thiếu dữ liệu, và từ chối so sánh khi phạm vi không tương thích.
   - `service.py`: `AdGrowthHistoryService` (keyset pagination `history.v1` cho snapshot quảng cáo, fail-closed `SourcePolicyRegistry`, từ chối domain nền tảng/tracking qua `domain_normalization`, DB rỗng trả kết quả rỗng/404 hợp lệ không gọi Gateway/AI).

---

## 2. Kết quả kiểm thử, Migration PG 17 local & Hiệu năng

Thực hiện hoàn toàn offline với fixture và PostgreSQL 17 cục bộ (`toolnet_ads_search_test`), **không chạm Neon**:

- **Alembic local PG 17**:
  - `alembic upgrade head` (`6b3b8659c3af → de0a6b6edd30`), `alembic check`, `alembic downgrade 6b3b8659c3af`, `alembic upgrade head`, `alembic check` → **`No new upgrade operations detected.`** tại head **`de0a6b6edd30 (head)`**.
- **Ruff** (`.venv/bin/ruff check backend tests migrations`): `All checks passed!`
- **Mypy** (`.venv/bin/mypy --follow-imports=silent backend tests/unit/test_growth_history_logic.py tests/integration/test_growth_history_postgres.py`): `Success: no issues found in 160 source files`
- **Offline import + reverse + `create_app()` + AST boundary check** (chặn `socket`): `VERIFICATION_STATIC_OK modules=157 violations=0`
- **Diff hygiene** (`git diff --check`): exit `0`
- **Benchmark PostgreSQL 17 có mục tiêu** (`test_pg_history_benchmark_and_explain_indexes`: 120 ads × 3 ngày = 360 snapshot rows, 6 Fanpages, 1 verified domain; `EXPLAIN (ANALYZE, FORMAT TEXT)` xác nhận dùng `ix_ad_tracking_snapshots_ad_date` / `ix_ad_tracking_snapshots_ad_observed_at` và `ix_ad_tracking_snapshots_page_date`):
  - `BENCHMARK_TASK09_PG17 ad_queries=10 ad_ms=76.13 fp_queries=9 fp_ms=136.20 dom_queries=6 dom_ms=143.39 ov_queries=5 ov_ms=215.84`
- **Final Full Pytest Suite** (`.venv/bin/pytest -q` trên PG 17 cục bộ, chạy đúng 1 lần sau chỉnh sửa code/test cuối cùng):
  - **`812 passed, 1 warning in 82.63s (0:01:22)`**, **`0 skipped`** (`804` test nền + `8` test mới trong [test_growth_history_logic.py](file:///root/ToolNet-ADS-Search/tests/unit/test_growth_history_logic.py) & [test_growth_history_postgres.py](file:///root/ToolNet-ADS-Search/tests/integration/test_growth_history_postgres.py); 1 `StarletteDeprecationWarning` có sẵn).

---

## 3. Nghiệm thu Neon Database (`de0a6b6edd30`)

- **Xác minh kết nối & database riêng**: cả `SEARCH_DATABASE_URL` (pooled `-pooler`) và `SEARCH_DIRECT_DATABASE_URL` (direct) cùng trỏ đúng Neon database **`toolnet-ads-search`**, `schema = public`, PostgreSQL `17.12 (82f091e)`, `transaction_read_only = off`, `alembic_version = 6b3b8659c3af`, 11 bảng ứng dụng ban đầu có `0` bản ghi. Toàn bộ cờ live/collector/sync/cleanup/vision/video-url giữ nguyên `False` (`local_search_enabled = True`).
- **Migration qua direct endpoint (`SEARCH_DIRECT_DATABASE_URL`)**:
  - `alembic current`: `6b3b8659c3af`
  - `alembic heads`: `de0a6b6edd30 (head)`
  - `alembic upgrade head`: `6b3b8659c3af -> de0a6b6edd30`
  - `alembic current`: **`de0a6b6edd30 (head)`**
  - `alembic check`: **`No new upgrade operations detected.`**
- **Xác minh catalog qua pooled endpoint (`SEARCH_DATABASE_URL`)**:
  - 5 bảng mới tồn tại hợp lệ: `ad_tracking_snapshots` (`24` cột), `ad_snapshot_domains` (`3` cột), `fanpage_tracking_snapshots` (`15` cột), `creative_group_snapshots` (`15` cột), `creative_group_snapshot_members` (`9` cột).
  - 4 cột mới trong `advertisement_observations`: `last_confirmed_at` (`timestamptz`), `confirmation_count` (`int4`), `is_verified_observation` (`bool`), `creative_count` (`int4`).
  - Tổng **89 valid indexes** (`indisvalid = True`, `indisready = True`, `0` invalid), bao gồm đầy đủ **16 index mới** (`ix_fanpage_tracking_snapshots_fanpage_id`, `ix_fanpage_tracking_snapshots_page_date`, `ix_ad_tracking_snapshots_ad_date`, `ix_ad_tracking_snapshots_ad_observed_at`, `ix_ad_tracking_snapshots_date_ad`, `ix_ad_tracking_snapshots_page_date`, `ix_ad_tracking_snapshots_provider_observed`, `ix_cg_snapshots_date`, `ix_cg_snapshots_group_id_date`, `ix_cg_snapshots_group_key_date`, `ix_ad_snapshot_domains_domain_snapshot`, `ix_cg_snapshot_members_ad_snapshot`, `ix_cg_snapshot_members_page_snapshot`, `ix_cg_snapshot_members_snapshot_id`, `ix_advertisement_observations_ad_observed_at`, `ix_advertisement_observations_verified_observed`).
  - Tổng **150 validated constraints** (`98` CHECK, `19` FK, `18` UNIQUE, `15` PK, `convalidated = True`, `0` unvalidated), trong đó **48** constraint thuộc các bảng TASK 09 và cột mới trên `advertisement_observations`.
- **Smoke test chỉ đọc qua pooled URL** (`SET TRANSACTION READ ONLY`, không insert dữ liệu giả, không gọi AI/Gateway; thử cả `SourcePolicyRegistry()` rỗng mặc định và policy read-only trong bộ nhớ để thực thi SQL thật trên Neon):
  - `get_advertisement_history`, `get_creative_group_history`, `get_fanpage_history`, `get_domain_history` trên DB rỗng đều trả `HistoryTargetNotFoundError` đúng contract.
  - `get_growth_overview` cho các cửa sổ `5d`, `7d`, `14d`, `30d` đều trả `observed_ads=0`, `daily_timeline=[]`, `period_comparison.comparison_status="insufficient_data"`, `percentage_change=None`, `latest_observation_at=None`.
  - `data_coverage` tương ứng trả `0/5`, `0/7`, `0/14`, `0/30` với `interpolated=False` và `missing_observation_dates` đầy đủ.
  - Sau smoke test, toàn bộ **16** bảng ứng dụng trên Neon giữ nguyên **`0` bản ghi**, `alembic_version = de0a6b6edd30`, và toàn bộ cờ live/collector/sync/cleanup/vision/video-url giữ **`False`**.

---

## 4. Giới hạn còn lại

- Chưa có dữ liệu thu thập live từ Gateway/Provider; chưa mở public HTTP routes hoặc giao diện Customer/Admin cho lịch sử theo dõi & biểu đồ (thuộc TASK 17).
- Chưa triển khai Burst Index hoặc Scaling Score (thuộc **TASK 10**).
