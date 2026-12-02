# TASK 06 — Neon Migration & Database Acceptance

Updated: 2026-12-02 (UTC+7)<br>
Baseline: Commit `9dcf18c` | `758 passed, 0 skipped` (PostgreSQL 17 local)<br>
Status: **DONE** (trong phạm vi phát triển và nghiệm thu database)<br>
Sub-task Progression: TASK 06.1 **DONE** | TASK 06.A **DONE** | TASK 06.2 **DONE OFFLINE** | TASK 06.3 **DONE — Neon schema verified** | TASK 06.4 **DONE — Neon schema verified** | TASK 04 **IN PROGRESS** | TASK 07 **NEXT** | Roadmap Progress: **5/19**.

---

## 1. Xác minh định danh & kết nối Neon

Trước khi thực hiện migration, hệ thống kiểm tra bằng `get_settings()` (từ `.env`, không sửa `.env` và không in credential):

- `SEARCH_DATABASE_URL` (pooled endpoint có hậu tố `-pooler`) và `SEARCH_DIRECT_DATABASE_URL` (direct endpoint không có `-pooler`) trỏ cùng Neon project ID, cùng username và cùng database riêng **`toolnet-ads-search`** (`public` schema, PostgreSQL `17.12` trên `aarch64-unknown-linux-gnu`), `transaction_read_only = off`, **không** chạm tới database ToolNet ADS API.
- Cả hai kết nối pooled và direct đều xác nhận trước migration:
  - 9 bảng ứng dụng (`advertisements`, `fanpages`, `creatives`, `domains`, `advertisement_domains`, `advertisement_observations`, `advertisement_sources`, `collector_jobs`, `ingestion_batches`) và bảng `alembic_version` đang ở trạng thái **0 bản ghi** (`row_counts = 0`).
  - `alembic_version` hiện hành trên Neon là **`188e470f575e`**.
  - Quyền `CREATE` trên database/schema đạt (`has_create_priv = True`) và extension `pg_trgm` phiên bản `1.6` khả dụng để cài đặt.

---

## 2. Kết quả đồng bộ Migration qua Direct Endpoint

Thực hiện trực tiếp qua `SEARCH_DIRECT_DATABASE_URL` (được kiểm tra nghiêm ngặt bởi `migrations/env.py`, không reset database, không `stamp head`):

- `alembic current` (trước migration): `188e470f575e`
- `alembic heads`: `baf8c366387c (head)` (chuỗi `188e470f575e → dc37bcce0f99 → baf8c366387c`)
- `alembic upgrade head`:
  - `Running upgrade 188e470f575e -> dc37bcce0f99, add local search normalized fields and indexes`
  - `Running upgrade dc37bcce0f99 -> baf8c366387c, add collector job lifecycle lease and retention indexes`
- `alembic current` (sau migration): **`baf8c366387c (head)`**
- `alembic check` (sau migration): **`No new upgrade operations detected.`** (0 schema drift).

---

## 3. Xác minh Schema Catalog & Pooled URL trên Neon

Truy vấn danh mục hệ thống (`pg_extension`, `information_schema.columns`, `pg_attribute`, `pg_index`, `pg_constraint`) qua **`session_transaction()` (pooled URL `SEARCH_DATABASE_URL`)** xác nhận:

1. **Extension `pg_trgm`**: đã cài đặt hợp lệ phiên bản **`1.6`**.
2. **Normalized Search Fields & Generated `TSVECTOR`**:
   - `advertisements.title_normalized` (`text`), `body_normalized` (`text`), `description_normalized` (`text`).
   - `fanpages.page_name_normalized` (`text`).
   - `advertisements.search_vector` (`tsvector`, `attgenerated = 's'` STORED):
     `((setweight(to_tsvector('simple'::regconfig, COALESCE(title_normalized, ''::text)), 'A'::"char") || setweight(to_tsvector('simple'::regconfig, COALESCE(body_normalized, ''::text)), 'B'::"char")) || setweight(to_tsvector('simple'::regconfig, COALESCE(description_normalized, ''::text)), 'C'::"char"))`.
3. **GIN, Trigram, Search & Retention Indexes**:
   - Tổng cộng **48 indexes**, toàn bộ **`indisvalid = True`** (`36` baseline từ `188e470f575e` + `9` từ `dc37bcce0f99` + `3` từ `baf8c366387c`).
   - Toàn bộ 12 index bổ sung mới đều hợp lệ:
     - GIN (`pg_trgm`/FTS/JSONB): `ix_advertisements_search_vector` (`gin`), `ix_advertisements_title_norm_trgm` (`gin`), `ix_advertisements_publisher_platforms` (`gin`), `ix_fanpages_page_name_fts` (`gin`), `ix_fanpages_page_name_trgm` (`gin`), `ix_domains_verified_registrable_trgm` (`gin`), bên cạnh `ix_advertisements_search_text_fts` từ `188e470f575e`.
     - B-tree & Partial Retention/Lease: `ix_advertisements_library_id`, `ix_advertisements_page_id`, `ix_advertisements_first_seen_at`, `ix_advertisement_sources_retention_expires_at`, `ix_collector_jobs_running_lease`, `ix_collector_jobs_completed_at`.
4. **Collector Job Lifecycle, Lease & Retention Columns / Constraints**:
   - Bảng `collector_jobs` có đầy đủ: `worker_id` (`character varying`), `heartbeat_at` (`timestamp with time zone`), `lease_expires_at` (`timestamp with time zone`), `deadline_at` (`timestamp with time zone`), `cursor_context` (`text`), `page_budget` (`integer`, `NOT NULL`).
   - Tổng cộng **84 constraints** (`57` CHECK + `8` FOREIGN KEY + `9` PRIMARY KEY + `10` UNIQUE), toàn bộ đều **`convalidated = True`** (bao gồm `ck_collector_jobs_page_budget_nonnegative` và `ck_collector_jobs_lease_after_heartbeat`).

---

## 4. Smoke Test Chỉ Đọc qua Pooled Connection

Thực thi read-only smoke test trên Neon qua `session_transaction()` (pooled `SEARCH_DATABASE_URL`), **không insert dữ liệu giả**, không gọi AI hoặc Gateway:

- `check_search_database(session)` → `True`.
- `LocalSearchService.search(LocalSearchQuery(keyword="Dép nam"), execution_mode="local_only")` (thử nghiệm cả với `SourcePolicyRegistry` rỗng mặc định và read-only policy trong bộ nhớ): trả `items=[]`, `returned_count=0`, `data_source="local"`, `upstream_attempted=False`.
- `AdsLibraryService.browse(...)` qua tất cả 4 tab (`all`, `new_5d`, `active`, `stopped`): đều trả danh sách rỗng hợp lệ `(returned_count=0, has_more=False, data_source="local", upstream_attempted=False)`.
- Sau smoke test, toàn bộ 9 bảng trên Neon vẫn giữ nguyên **`0` dòng**.

---

## 5. An toàn Cấu hình & Giới hạn còn tồn tại

- Toàn bộ 6 cờ kích hoạt live/sync/cleanup được giữ nguyên **`false`**:
  - `ADS_LIVE_REQUESTS_ENABLED=false`
  - `COLLECTOR_LIVE_REQUESTS_ENABLED=false`
  - `COLLECTOR_ENABLED=false`
  - `ADS_SYNC_ENABLED=false`
  - `ADS_SYNC_AUTO_ENABLED=false`
  - `ADS_RETENTION_CLEANUP_ENABLED=false`
- Không chạy cron hoặc worker daemon; không sửa source code và giữ nguyên baseline offline **758 tests passed, 0 skipped** tại commit `9dcf18c`.
- **Technical debt & giới hạn còn lại (giữ nguyên trong Master Plan)**:
  1. **Live collection chưa nghiệm thu**: chưa thu thập dữ liệu quảng cáo thực tế từ Gateway/providers.
  2. **Source storage policies chưa xác minh**: chưa đăng ký quyền lưu trữ thương mại live verified trong `SourcePolicyRegistry` (mặc định fail-closed).
  3. **Field-level provenance blocker**: `advertisements` và `fanpages` chưa có cột provenance theo từng trường; dữ liệu đa nguồn có nguồn hết hạn/thu hồi tiếp tục áp dụng kiểm dịch fail-closed ở cấp quảng cáo trước khi khai thác dữ liệu đa nguồn thực tế.
