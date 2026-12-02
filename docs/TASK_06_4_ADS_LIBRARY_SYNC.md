# TASK 06.4 — ADS Library, Data Synchronization & Retention

Updated: 2026-12-02 (UTC+7)<br>
Status: **DONE OFFLINE** (within TASK 06.4 scope) | **NEON MIGRATION PENDING** (revisions `dc37bcce0f99` and `baf8c366387c` tested on local PostgreSQL 17 only; Neon not touched).<br>
Task Progression: TASK 06.1 **DONE**, TASK 06.A **DONE**, TASK 06.2 **DONE OFFLINE**, TASK 06.3 **DONE OFFLINE**, TASK 06.4 **DONE OFFLINE**, TASK 06 overall **IN PROGRESS** (pending Neon migrations `dc37bcce0f99`/`baf8c366387c` and live verified source policies), TASK 04 **IN PROGRESS**, total roadmap progress **4/19**.

---

## 1. Mục tiêu & Kiến trúc Modular Monolith

Mở rộng đúng ranh giới modular monolith hiện có (`API → Services → Repositories → DB`, `Services → Providers`, `Workers → Services`), áp dụng Guard Clauses / Early Return và fail-closed ở mọi đường dữ liệu và chi phí:

- `backend/app/repositories/source_policy.py`: tách predicate source/retention policy dùng chung cho cả `AdSearchRepository` và `DiscoveryRepository` (`aliased(AdvertisementSource)` + `.correlate(Advertisement)` để tránh lỗi SQLAlchemy auto-correlation trên query join nguồn).
- `backend/app/repositories/discovery.py` (`DiscoveryRepository`): truy vấn tổng hợp thống kê kho quảng cáo theo quyền nguồn (`permitted_providers`, `provider_allowed_countries`, chưa hết hạn).
- `backend/app/repositories/retention.py` (`RetentionRepository`): dọn dẹp theo batch có kiểm soát cho quảng cáo hết hạn/thu hồi quyền, kiểm dịch fail-closed quảng cáo đa nguồn, xóa URL creative không public còn sót (phòng thủ nhiều lớp cùng check constraint), xóa Fanpage mồ côi và nhật ký `CollectorJob` quá hạn.
- `backend/app/repositories/ingestion.py` (`CollectorJobRepository`): mở rộng `enqueue_or_get`, `claim_queued_by_id`, `claim_next_queued` (`FOR UPDATE SKIP LOCKED`), `consume_claimed_job`, `renew_lease`, `mark_interrupted_stale_jobs`, và `delete_expired_completed_jobs`.

---

## 2. ADS Library & Repository Statistics (`services/discovery/`)

- `backend/app/services/discovery/schemas.py`, `library.py`, `statistics.py`, `__init__.py`:
  - **`AdsLibraryService`**: duyệt thư viện quảng cáo local mặc định qua `LocalSearchService(..., execution_mode="local_only")`:
    - Không yêu cầu từ khóa, không gọi Gateway, không gọi AI, không tiêu tốn credit, không tải media, không chạy `COUNT(*)` khi browse.
    - Hỗ trợ tab: `all`, `new_5d` (cửa sổ 5 ngày gần nhất tính theo `start_date` thực tế `[as_of_date - 4d, as_of_date]`, **không** dùng `first_seen_at` hoặc `NULL start_date` thay thế), `active`, `stopped` (`inactive`/`paused`, **không** gộp `unknown`).
    - Hai tab `ready_to_scale` và `weekly_breakout` bị từ chối rõ ràng với `UnsupportedFilterError("tab")` cho đến TASK 09–12; không tạo điểm tăng trưởng giả.
    - Khi database hoặc phạm vi filter rỗng: trả danh sách rỗng, không tự fallback sang dữ liệu DEMO.
  - **`AdsLibraryStatisticsService`**: thống kê theo yêu cầu rõ ràng (on-demand), không trả `estimated_spend`/`estimated_reach`/`scaling_score`, fail-closed nếu `SourcePolicyRegistry.storable_providers()` rỗng.

---

## 3. Synchronization, Job Lifecycle & Retention (`services/collector/`)

- `backend/app/services/collector/synchronization.py` (`AdsSynchronizationService`):
  - Hỗ trợ `sync_keyword`, `sync_fanpage`, `refresh_known`, `continue_cursor` tái sử dụng `SearchService` (Gateway Client duy nhất) và `BatchIngestionCoordinator`, mặc định giới hạn `page_budget=1` mỗi job và không giữ DB transaction trong lúc gọi HTTP.
  - Bắt buộc qua mọi preflight guard (`ads_sync_enabled`, `ads_sync_auto_enabled` nếu `is_automatic`, `collector_enabled`, `ads_live_requests_enabled`, `upstream_access.authorized`, `remaining_customer_budget`, `provider_quota_available`, `SourcePolicyRegistry`).
  - Bảo vệ idempotency nghiêm ngặt: replay `succeeded`/`partial` trả kết quả đã lưu (`0` Gateway request); job `failed`/`cancelled`/`running` trùng key trả `DuplicateCollectorJobError` — **không** tự gọi lại upstream và **không** tự reset `idempotency_key`.
- `backend/app/services/collector/lifecycle.py` (`JobLifecycleService`):
  - Enqueue, atomic claim (`FOR UPDATE SKIP LOCKED`), lease renewal theo heartbeat, phát hiện job `running` bị gián đoạn do crash khi hết hạn `lease_expires_at` hoặc `deadline_at` và chuyển về `failed` với `error_code = "JOB_INTERRUPTED_STALE_LEASE"` cùng các `IngestionBatch` đang mở.
- `backend/app/services/collector/retention.py` (`RetentionService`):
  - Mặc định `dry_run=True` (đếm trước khi xóa); `dry_run=False` bị khóa mặc định bởi `ADS_RETENTION_CLEANUP_ENABLED=false` (`RetentionDisabledError`).
  - Với quảng cáo đa nguồn có ít nhất một nguồn hợp lệ và một nguồn hết hạn/thu hồi: vì `advertisements` chưa lưu provenance ở mức từng cột, hệ thống giữ lại row nguồn hợp lệ, xóa `creatives` + `advertisement_observations` của provider hết hạn, xóa `permission_metadata`, đánh dấu `permission_status = "expired"`, và tiếp tục loại quảng cáo khỏi kết quả Library/Search/Statistics theo cơ chế fail-closed.

---

## 4. Worker Entrypoints (`backend/app/workers/`)

- `backend/app/workers/base.py`, `collector.py`, `maintenance.py`, `__init__.py`:
  - `CollectorSyncWorker` (`run_sync`, `run_batch`, `claim_queued_job`, `execute_claimed_job`) và `MaintenanceWorker` (`run_once`): chỉ gọi `services/`, không chứa SQL, không gọi HTTP/providers trực tiếp, không tự khởi động khi import hoặc cùng `create_app()`, không có vòng lặp polling vô hạn, không cron/daemon/Celery/Redis.
  - Có validate input qua Pydantic, giới hạn `max_concurrency` bằng `asyncio.Semaphore`, timeout (`CollectorTimeoutError`), và graceful shutdown (`request_shutdown()`, `shutdown(grace_seconds=...)`, opt-in `install_signal_handlers()`).

---

## 5. Configuration & Database Migration (`baf8c366387c`)

- Thêm 4 cấu hình mặc định an toàn trong `backend/app/core/config.py` và `.env.example`:
  - `ADS_SYNC_ENABLED=false`
  - `ADS_SYNC_AUTO_ENABLED=false`
  - `ADS_RETENTION_CLEANUP_ENABLED=false`
  - `ADS_RETENTION_BATCH_SIZE=100`
- Tạo Alembic revision `migrations/versions/baf8c366387c_add_collector_job_lifecycle_lease_and_.py` (`down_revision = 'dc37bcce0f99'`):
  - Bổ sung trên `collector_jobs`: `worker_id`, `heartbeat_at`, `lease_expires_at`, `deadline_at`, `cursor_context`, `page_budget`, check constraints `ck_collector_jobs_page_budget_nonnegative` và `ck_collector_jobs_lease_after_heartbeat`, partial indexes `ix_collector_jobs_running_lease` và `ix_collector_jobs_completed_at`.
  - Bổ sung partial index `ix_advertisement_sources_retention_expires_at` trên `advertisement_sources`.
- Đã kiểm thử `upgrade head` → `alembic check` → `downgrade dc37bcce0f99` → `upgrade head` → `alembic check` trên PostgreSQL 17 local (`toolnet_ads_search_test`), revision hiện tại `baf8c366387c (head)`. **Neon chưa áp dụng cả `dc37bcce0f99` và `baf8c366387c`.**

---

## 6. Kiểm thử & Kết quả Nghiệm thu

- Test mới (20 ca):
  - `tests/unit/test_discovery_library_and_statistics.py`: 6 unit test cho Library tabs (`all`, `new_5d`, `active`, `stopped`), từ chối tab deferred/xung đột, rỗng không fallback DEMO, `AdsLibraryStatisticsService` fail-closed.
  - `tests/unit/test_collector_sync_lifecycle_retention.py`: 4 unit test cho preflight guards, budget 1 trang, bảo vệ non-retryable failed key & idempotent replay, `RetentionDisabledError`.
  - `tests/unit/test_workers.py`: 5 unit test cho import không side-effect, `create_app()` không khởi chạy worker, giới hạn concurrency/batch, timeout, graceful shutdown, `execute_claimed_job` identity check, `MaintenanceWorker`.
  - `tests/integration/test_task06_4_postgres.py`: 5 PostgreSQL 17 integration test end-to-end cho ADS Library + Statistics, `sync_keyword`/`continue_cursor`/`sync_fanpage`/`refresh_known` với `MockTransport`, đua claim nguyên tử + phát hiện stale lease sau crash, retention `dry_run` + xóa thực + kiểm dịch mixed-source, và worker timeout cleanup.
- Lệnh kiểm tra sau chỉnh sửa cuối cùng:
  - Ruff (`backend tests migrations`): **All checks passed** (0 lỗi).
  - Mypy (`backend` + 4 test files mới, `--follow-imports=silent`): **Success: no issues found in 130 source files**.
  - Offline isolated & reverse import check (`socket` blocked): **125 module `backend.app.*` pass**, 0 circular dependency.
  - AST import boundary check (5 luật kiến trúc): **0 vi phạm**.
  - `alembic check` trên local PostgreSQL 17: **No new upgrade operations detected** (`baf8c366387c (head)`).
  - Final full pytest suite trên PostgreSQL 17 local: **`758 passed, 0 skipped`** (1 pre-existing `StarletteDeprecationWarning`) trong **64.05s**.

## 7. Giới hạn còn lại

- Chưa chạy Alembic revisions `dc37bcce0f99` và `baf8c366387c` trên Neon database (`NEON MIGRATION PENDING`).
- Các flag `ADS_SYNC_ENABLED`, `ADS_SYNC_AUTO_ENABLED`, `ADS_RETENTION_CLEANUP_ENABLED`, `COLLECTOR_ENABLED`, `ADS_LIVE_REQUESTS_ENABLED` giữ nguyên `false` mặc định; chưa bật thu thập tự động, cron hoặc worker daemon production.
- Vì `advertisements` chưa có provenance theo từng cột, quảng cáo đa nguồn bị hết hạn/thu hồi một phần vẫn được giữ kiểm dịch fail-closed thay vì hiển thị một phần trường.
