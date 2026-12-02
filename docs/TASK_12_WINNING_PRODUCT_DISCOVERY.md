# TASK 12 — Khám phá sản phẩm tiềm năng (Winning Product Discovery)

Updated: 2026-12-02 (UTC+7)

Trạng thái: **DONE — Neon schema verified** (`9e61a1f84c20`, nối sau `d4ca08fcb15b`). Chỉ hoàn thành backend; TASK 13 tiếp theo, TASK 04 vẫn IN PROGRESS, tiến độ **11/19**.

## Delivered scope

- Dùng lại Local Search cho các tab `all`, `new_5d`, `ready_to_scale` và `weekly_breakout`, cùng bộ filter/sort, phân trang keyset local và metadata freshness/coverage; không fallback sang Gateway. Các tab `active` và `stopped` hiện có vẫn được giữ.
- Tab 5 ngày chỉ nhận ngày bắt đầu từ observation nguồn đã xác minh, khớp ngày bắt đầu của quảng cáo. Không dùng first-seen thay cho ngày bắt đầu bị thiếu.
- Tab sẵn sàng scale và bứt phá tuần chỉ dùng điểm TASK 10 đã lưu khi snapshot hiện tại/baseline, evidence, coverage, độ mới, quyền provider và scope điểm thỏa điều kiện cấu hình. Không tính lại điểm hoặc tự tạo lịch sử.
- `WinningProductService` chỉ nhóm theo evidence sản phẩm tường minh đã xác minh với định danh brand/model ổn định. Ghi evidence cần quyền lưu hiện hành và verification reference hợp lệ; evidence hết hạn/đã thu hồi bị loại. Định danh sản phẩm tách biệt với phân loại creative trùng.
- Kết quả có số liệu quan sát, tối đa một số quảng cáo đại diện, scoring/analytics hợp lệ nếu có, các mốc tăng trưởng đã quan sát, lý do xếp hạng, độ bao phủ dữ liệu và disclaimer rằng tín hiệu WIN không chứng minh doanh số hoặc lợi nhuận. Thiếu evidence được giữ ở trạng thái chưa đủ dữ liệu, không điền số giả.

## Scope and limitations

Việc nhóm sản phẩm chỉ giới hạn trong **các quảng cáo được phép xuất hiện trên trang Local Search hiện tại**. Một nhóm có thể xuất hiện lại ở trang sau; số đếm/xếp hạng không đại diện cho toàn bộ kho dữ liệu. Không tuyên bố đã nhóm toàn kho nội bộ hoặc toàn bộ Meta Ads Library. Chỉ sản phẩm có evidence tường minh đã xác minh mới được nhóm; caption chưa xác minh hoặc hình ảnh tương tự không đủ để kết luận cùng sản phẩm. Không bổ sung UI/API sản phẩm, nguồn live, lời gọi AI/Gateway/ADS hoặc workflow campaign của TASK 13.

## Verification

- Đồ thị phụ thuộc: phân tích **186** module Python backend, có **0 chu trình import tĩnh** sau khi loại import chỉ nằm trong `TYPE_CHECKING`. Cả **63** public analytics exports đều phân giải được; kiểm thử startup xác nhận import Local Search/Analytics theo cả hai thứ tự.
- Full pytest trên PostgreSQL **17.12 local**: **926 passed**, một cảnh báo deprecation Starlette/httpx có sẵn. Lần chạy đầu có hai lỗi setup do integration module chưa export fixture `pg_engine`; bổ sung fixture alias đã sửa setup, không đổi hành vi sản phẩm.
- Ruff pass trên `backend`, `tests`, `migrations`; Mypy pass trên 11 production module thuộc phạm vi thay đổi.
- Neon pooled và direct cùng xác nhận database `toolnet-ads-search`, role `toolnet-ads-search_owner`, PostgreSQL **17.12**, baseline `d4ca08fcb15b`. Đã áp dụng đúng một lần `d4ca08fcb15b → 9e61a1f84c20` qua `SEARCH_DIRECT_DATABASE_URL`.
- `alembic current` và `heads` đều báo `9e61a1f84c20 (head)`; `alembic check` không phát hiện sai khác. Catalog pooled xác nhận `advertisement_product_evidence` có 12 cột, 5 constraint đã validate và 4 index hợp lệ.
- Pooled smoke gọi `WinningProductService.discover` trong transaction chỉ đọc; trả trang local rỗng hợp lệ. Cả 21 bảng ứng dụng có 0 dòng trước và sau smoke. Không thêm test/benchmark/sản phẩm giả lên Neon.
- Secret/runtime-artifact scan có 0 phát hiện trên 25 staged paths; không stage `.env`, runtime output, database dump hoặc upload. `git diff --cached --check` pass và staged paths đã được rà soát.

## Handoff

TASK 13 là bước tiếp theo. TASK 04 vẫn IN PROGRESS vì contract và quyền truy cập các nguồn social/video chưa xác minh. Service chỉ dùng dữ liệu local; không hàm ý bao phủ toàn kho, bảo đảm lợi nhuận hoặc đã có UI/API production.
