# TASK 11 — Spend & Reach Estimation

Updated: 2026-12-02 (UTC+7)

Status: **DONE — Neon schema verified** — tiếp tục và nghiệm thu working tree từ phiên triển khai trước, không triển khai lại từ đầu.

Alembic local/Neon: **`3488a1c99641 (head)`** | Full pytest: **889 passed, 0 skipped** | Tiến độ: **10/19** | **TASK 12 NEXT**, TASK 04 vẫn **IN PROGRESS**.

## Phạm vi triển khai

- Giữ kiến trúc `Services → Repositories → DB`; không thêm API route, UI, worker tự chạy hoặc TASK 12.
- `schemas/metrics.py`: contract chung cho evidence, phạm vi đo, tiền tệ, classification và context so sánh. Phạm vi đo không được suy ra từ quốc gia của truy vấn.
- `services/analytics/estimation/`: `AdEstimationService`, calculator thuần Decimal, normalization offline, benchmark registry được inject và các schema giải thích kết quả.
- `models/estimation.py`, `repositories/{metric_evidence,estimation,estimation_search}.py`: tách evidence nguồn khỏi kết quả ToolNet; batch upsert, đọc theo quyền, kiểm tra fingerprint/expiry và retention có giới hạn.
- Collector Mode A nhận evidence caller đã có; cache replay không tạo observation mới. Evidence mới hơn vô hiệu hóa khả năng đọc estimate cũ qua fingerprint; cleanup xử lý hết hạn/thu hồi.
- Local Search hỗ trợ `estimated_spend_min/max`, `estimated_reach_min/max`, sort `estimated_spend`/`estimated_reach` và trả payload có nguồn/công thức/giả định.

## Công thức và điều kiện sử dụng

| Metric | Công thức khoảng | Version |
|---|---|---|
| Spend | `[impressions_min / 1000 × CPM_min, impressions_max / 1000 × CPM_max]` | `spend-cpm-v1.0` |
| Reach | `[floor(impressions_min / frequency_max), ceil(impressions_max / frequency_min)]` | `reach-frequency-v1.0` |

Chỉ tính khi impressions có evidence đã xác minh, đủ hai cận, đúng provider/phạm vi/thời gian và chưa hết retention; benchmark phải có nguồn, phương pháp, version, xác minh, thời hạn và phạm vi phù hợp. Spend yêu cầu tiền tệ rõ ràng; không đổi ngoại tệ. Frequency phải ≥ 1. Spend làm tròn ra ngoài tới 6 chữ số thập phân; precision vượt giới hạn trả thiếu dữ liệu.

Registry production mặc định **rỗng**. Không có benchmark CPM/frequency thị trường được tạo hoặc cài đặt trong lần finalize. Fixture tổng hợp đã có chỉ dùng kiểm tra phép tính trên local, không được đưa lên Neon hoặc coi là benchmark thật. Thiếu căn cứ trả `INSUFFICIENT_DATA`, hai cận `null` và lý do; không bịa số 0. Số 0 chỉ hợp lệ khi evidence thực sự ghi nhận 0 và các điều kiện khác đều đạt.

Tách `SOURCE_REPORTED`, `SOURCE_ESTIMATED`, `TOOLNET_ESTIMATED` và `INSUFFICIENT_DATA`. `eu_total_reach` giữ `region:EU`; audience tiềm năng không trở thành reach thực tế hoặc impressions. DTO `MetaOfficialMetricPayload` chỉ là normalization tương thích offline, chưa phải provider production được đăng ký. Không suy diễn spend/reach từ ngày chạy, creative, duplicate, Burst Index hoặc Scaling Score; không cộng nhiều provider, chuyển geography hay ngoại suy kỳ đo.

Filter và sort đều so sánh **cận dưới**, cùng provider, geography, platform, media type, kỳ đo và tiền tệ tương thích. Context bắt buộc; thiếu context bị từ chối rõ. `NULLS LAST` cả hai chiều, tie-breaker ổn định, keyset `local.v1` giữ Decimal tới micro-unit và gắn fingerprint với context/filter/sort. Search thông thường không cần estimate để quảng cáo được xuất hiện.

## Kiểm chứng local sau lần chỉnh sửa cuối

- PostgreSQL **17.12**, database loopback riêng `toolnet_ads_search_test`; test dữ liệu có transaction rollback/savepoint và chặn mạng ngoài.
- Ruff scoped **pass**; Mypy scoped **pass, 29 source files**.
- Sửa đúng hai vấn đề kiểm tra tĩnh: hai biểu thức `Decimal` trong test overflow theo Ruff; thêm assertion non-null trước khi đọc `.id` trong test database foundation. Không đổi thuật toán production hoặc viết lại module.
- Import ngược thứ tự **177 module** và `create_app()` với socket bị chặn **pass**; kiểm tra AST boundary **0 vi phạm**, OpenAPI **0 product routes**.
- `alembic current` / `heads`: **`3488a1c99641 (head)`**; history xác nhận **`f8b5ec856d8c → 3488a1c99641`**; `alembic check`: **`No new upgrade operations detected.`** Local đã ở head khi tiếp tục phiên này, nên không downgrade hoặc áp dụng lại migration.
- Test mục tiêu: **68 passed in 9.91s**, gồm toàn bộ test TASK 11 và test foundation vừa sửa typing; **0 skipped**.
- Full pytest **chạy đúng một lần** trong phiên finalize: **889 passed, 0 skipped, 1 warning in 101.88s**. Giữ cảnh báo Starlette deprecation có sẵn.
- Các test PostgreSQL đã có kiểm tra source/estimate tách biệt, idempotency, cache replay, late update, quyền đa nguồn/thu hồi/expiry, geography/currency/period, missing benchmark, null, cả hai chiều sort, cursor Decimal và DB rỗng. Batch 5/100 quảng cáo được kiểm tra giữ **3 SQL queries**, search giữ **6 SQL queries**; EXPLAIN xác nhận hai partial index. Đây là fixture local, không phải số liệu quảng cáo thật hoặc benchmark CPM/frequency thị trường.

## Migration và nghiệm thu Neon

Migration `3488a1c99641` nối từ `f8b5ec856d8c`, chỉ thêm:

| Bảng | Cột | CHECK | FK cascade | UNIQUE | Index khai báo |
|---|---:|---:|---:|---:|---:|
| `advertisement_metric_evidence` | 19 | 9 | 2 | 1 | 3 |
| `advertisement_metric_estimates` | 26 | 8 | 3 | 1 | 4 |

Các unique identity giữ riêng provider/metric/scope/currency và formula version cho estimate. FK liên kết quảng cáo và cặp advertisement/provider; estimate tham chiếu evidence. Các CHECK bảo vệ khoảng không âm, thứ tự kỳ đo, classification, currency, EU scope và yêu cầu evidence/expiry cho kết quả computed. Partial indexes phục vụ spend/reach và expiry; payload dùng JSONB, số liệu `numeric(24,6)`.

- Preflight pooled/direct xác nhận cùng dedicated database **`toolnet-ads-search`**, PostgreSQL **17.12 (82f091e)**, role khớp cấu hình, schema `public`, revision ban đầu **`f8b5ec856d8c`**. Host pooled có `-pooler`, direct không có; hai endpoint ghép đúng nhau. Không ghi URL hoặc credential vào báo cáo.
- Qua **`SEARCH_DIRECT_DATABASE_URL`**: `alembic current` → `f8b5ec856d8c`; `heads` → `3488a1c99641`; upgrade đúng một revision **`f8b5ec856d8c → 3488a1c99641`**; `current` → **`3488a1c99641 (head)`**; `check` → **`No new upgrade operations detected.`** Không reset, downgrade hoặc chạy lại migration trên Neon.
- Catalog qua pooled URL xác nhận đủ tên/kiểu/nullability của **19 cột evidence** và **26 cột estimate**, JSONB, `numeric(24,6)`, timestamptz, default `is_valid=true`; đúng PK/UNIQUE, FK cascade và toàn bộ CHECK trong bảng trên. Evidence có **5 index** gồm 3 khai báo + PK/UNIQUE; estimate có **6 index** gồm 4 khai báo + PK/UNIQUE. Thứ tự cột và predicate của partial spend/reach/expiry indexes khớp model.
- Toàn schema `public`: **111 indexes valid/ready**, **185 validated constraints** (**121 CHECK, 25 FK, 18 PK, 21 UNIQUE**), bao gồm `alembic_version`; không có invalid index hoặc unvalidated constraint.
- Lượt kiểm tra catalog đầu dừng ở phép so sánh chuỗi predicate do PostgreSQL thêm cast `::text`. Đã chuẩn hóa cast/dấu ngoặc trong script nghiệm thu tạm rồi chạy lại riêng bước xác minh; không đổi schema/source, không chạy lại migration hoặc full pytest.
- Smoke test pooled: session dùng **`SET TRANSACTION READ ONLY`**, xác nhận `transaction_read_only=on`, thêm guard SQL ở client và gọi estimation với **`persist=False`**. Thử registry mặc định rỗng và policy chỉ đọc trong bộ nhớ để thực thi SQL thật; không thay quyền nguồn production hoặc cấp quyền ingestion live.
- Mỗi policy: **2 lượt Estimation Service** (batch rỗng, detail ID không tồn tại trả `EstimationTargetNotFoundError`) và **16 lượt Local Search**: context-only, từng min/max, khoảng spend/reach, bốn filter kết hợp, sort spend/reach asc/desc có/không filter kết hợp. Tổng **4 lượt estimation + 32 lượt search**; tất cả trả rỗng/not-found đúng contract, không cursor hoặc upstream call. Policy mặc định không mở session; policy trong bộ nhớ thực thi **70 SQL statements**, tính cả guard read-only.
- **20 transaction chỉ đọc** trong lượt xác minh hoàn chỉnh; **19 bảng ứng dụng giữ 0 bản ghi trước/sau**, revision giữ `3488a1c99641`, registry benchmark **0**, cả **12 cờ live/source/collector/sync/cleanup/vision/video-url giữ False**. Không insert dữ liệu quảng cáo/evidence/estimate/benchmark lên Neon.

## Giới hạn và bàn giao

- Chưa có benchmark production được xác minh hoặc dữ liệu live để kiểm chứng độ chính xác mô hình; không gán xác suất chính xác hay cam kết hiệu quả/doanh thu/ROAS.
- Quyền lưu trữ live và collector live vẫn chưa nghiệm thu; registry mặc định fail-closed. Không đổi `.env` hoặc bật cờ live.
- Không gọi AI/ADS API, không dùng credit, không reset/downgrade/insert fixture trên Neon, không sửa ToolNet ADS API và không deploy.
- Chưa triển khai TASK 12, customer/admin interface hoặc API sản phẩm. TASK 04 vẫn **IN PROGRESS**.
- Đã review **32 staged paths**; secret/runtime-artifact scan **0 findings**, gồm đối chiếu với secret thực trong `.env` mà không in giá trị. `git diff --check` và `git diff --cached --check` sạch; không stage credential, URL database, dump, log, cache hoặc output runtime. Commit nghiệm thu gồm code TASK 11 đã có, hai sửa kiểm tra tĩnh trong test và ba tài liệu.
