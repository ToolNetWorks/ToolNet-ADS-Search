# Customer Task 02.2 — Kịch bản chi tiêu và tiếp cận V1

V1 trả lời câu hỏi “với các giả định phân phối này, chi tiêu và tiếp cận của quảng cáo trong kỳ quan sát có thể là bao nhiêu?”. Đơn vị của chi tiêu là đồng tiền ghi cạnh CPM. Reach là số người trong cả kỳ giả định. Min và Max là kết quả của hai bộ giả định, chưa có xác suất bao phủ thống kê.

## Đầu vào và cách tính

| Tín hiệu | Cách dùng |
| --- | --- |
| Ngày chạy, thời gian hoạt động, trạng thái | Ưu tiên số giây hoạt động chia cho 86.400. Nếu chỉ có ngày chạy, giả định phân phối liên tục đến mốc quan sát. Khi cần, tính ngày từ ngày bắt đầu, ngày kết thúc và lần quan sát cuối. Quảng cáo dừng chỉ được tính cho kỳ đã quan sát. Thiếu thời gian, dữ liệu mâu thuẫn hoặc vượt giới hạn 3.650 ngày thì trả lý do và để trống cả sáu giá trị. |
| Nhóm creative, bản sao, biến thể | Dùng số thành viên nhóm đã nhận diện hoặc số lượng nhóm do nguồn công bố. Mức Min và Base giả định chia đều phân phối trong nhóm. Mức Max giả định quảng cáo đang xem nhận toàn bộ phân phối. Khi chưa xác định được nhóm, mô phỏng riêng quảng cáo. Các biến thể chia sẻ phân phối. Số bản sao không xác định số ad set. |
| Thị trường, ngành hàng, định dạng, vị trí, mục tiêu | Đối chiếu phạm vi của benchmark trong registry hiện có, gồm đồng tiền của CPM, kỳ hiệu lực và thời điểm quan sát. Thông tin còn thiếu có thể khiến một benchmark cụ thể bị loại. |
| Lịch sử creative | Burst Index và Scaling Score lấy từ kết quả chấm điểm lịch sử hợp lệ. Biểu đồ dùng snapshot theo nguồn, giữ bản ghi cuối theo ngày và ngắt đường ở ngày thiếu quan sát. Không suy diễn tăng trưởng từ số bản sao hiện tại. |

Kịch bản mặc định giả định cả nhóm có 500 / 1.000 / 2.000 lượt hiển thị mỗi ngày hoạt động. Nếu thiếu benchmark phù hợp, CPM minh họa là 3 / 5 / 8 USD và tần suất cả kỳ là 1 / 1,5 / 2. Đây là các tham số do ToolNet chọn cho kịch bản V1. Người xem có thể đổi cả ba bộ giá trị và đồng tiền tại trang chi tiết. Tất cả kịch bản đều ghi độ tin cậy thấp, kể cả khi một tham số có benchmark quan sát.

Với mỗi mức, lấy số ngày hoạt động nhân lượt hiển thị/ngày và tỷ lệ phân bổ để có lượt hiển thị giả định của quảng cáo. Chi tiêu bằng lượt hiển thị nhân CPM rồi chia 1.000. Reach bằng lượt hiển thị chia tần suất cả kỳ. Mức tiếp cận Min dùng tần suất cao nhất, Base dùng tần suất cơ sở và Max dùng tần suất thấp nhất. Cận dưới được làm tròn xuống, cận trên được làm tròn lên. Với cùng bộ tham số, các quảng cáo có tín hiệu giống nhau sẽ cho cùng kết quả.

Registry sẵn có có một mẫu quan sát chiến dịch tin nhắn của một nhà hàng tại Đà Nẵng, gồm ba chiến dịch trong quý II/2025. Cỡ mẫu, kỳ quan sát và nguồn được gửi cùng CPM hoặc tần suất khi đủ điều kiện áp dụng. Chưa tìm thấy công thức hoặc bộ hệ số công khai có thể tái lập từ trang tham chiếu. Không dùng các giá trị của quảng cáo Lee Boutique để đặt giá hoặc kiểm định sai số. [Bảng kết quả chiến dịch, trang 28](https://pqcdigital.vn/wp-content/uploads/2025/07/profile-pqc-digital.pdf#page=28) · [Trang tham chiếu Lee Boutique](https://ads-spy-tool.tech/facebook-ads-search?page_name=Lee+Boutique)

## Tích hợp

Kết quả nằm ở trường `predictive` trên quảng cáo trả về cho khách hàng. Sáu trường `estimated_spend_{min,base,max}` và `estimated_reach_{min,base,max}` đi cùng `mode`, `burst_index`, `scaling_score`, `confidence_level`, `estimation_method`, `benchmark_source`, `parameters`, `assumptions`, `currency` và `calculated_at`. Phương pháp V1 là `delivery_scenario_v1`. Hai trạng thái là `SCENARIO` và `INSUFFICIENT_DATA`.

Card và Detail hiển thị số liệu nguồn công bố trước, giữ phạm vi địa lý của reach. Phần kịch bản dùng bảng riêng. Thao tác điều chỉnh gọi `POST /api/v1/analytics/ads/{library_id}/delivery-scenario` trong phiên khách hàng trên bản ghi được phép hiển thị. Tham số tùy chỉnh chỉ dùng cho lần tính đó. Kịch bản không ghi vào Neon, các trường đo lường dùng cho bộ lọc, thứ tự kết quả hay chấm điểm. V1 không yêu cầu lượt hiển thị thực, migration hoặc gọi nhà cung cấp mới.

## Kiểm chứng và hiệu chỉnh

V1 có 0 chiến dịch Meta được cấp quyền có đủ số liệu thực để đối chiếu chi tiêu và reach cùng ID, thị trường và kỳ đo. MAE, WAPE và tỷ lệ giá trị thực nằm trong khoảng Min–Max đều chưa đo được. Tỷ lệ quảng cáo có thể chạy kịch bản được báo cáo riêng bên dưới. V2 cần dữ liệu Meta Ads theo quảng cáo và kỳ đo gồm ID đối chiếu, thị trường, tiền tệ, ngày, chi tiêu, lượt hiển thị và reach hợp nhất cho cả kỳ. Có thể dùng một tập chiến dịch cho hiệu chỉnh và giữ riêng những chiến dịch ở thời điểm sau để đo sai số.

## Nghiệm thu trên quảng cáo đã lưu

Đối chiếu cùng 12 Library ID của Customer Task 02 bằng phiên khách hàng production ngày 05/12/2026. Bản trước có 0/12 quảng cáo đủ điều kiện cho phép ước tính theo bằng chứng. Bản V1 bổ sung một loại kết quả riêng bằng giả định. Cả 12 dùng CPM và tần suất minh họa. Tỷ lệ dưới đây chỉ mô tả mẫu đã kiểm tra.

| Mẫu | Spend Min / Base / Max có giá trị | Reach Min / Base / Max có giá trị | Có Burst Index | Có Scaling Score |
| --- | --- | --- | --- | --- |
| Việt Nam, 6 quảng cáo | 6/6 cho mỗi mức | 6/6 cho mỗi mức | 0/6 | 0/6 |
| Ba Lan, 6 quảng cáo | 6/6 cho mỗi mức | 6/6 cho mỗi mức | 0/6 | 0/6 |
| Cộng | 12/12 cho mỗi mức | 12/12 cho mỗi mức | 0/12 | 0/12 |

- Quảng cáo Ba Lan `1205025372183884` có một ngày chạy. Với các giả định mặc định, chi tiêu là **1,50 / 5,00 / 16,00 USD** và reach là **250 / 667 / 2.000 người**. Phần số liệu nguồn hiển thị riêng EU Reach 24 và UK Reach 6.
- Quảng cáo Việt Nam `1421805025660719` có 607 ngày chạy trong kỳ quan sát. Chi tiêu theo kịch bản là **910,50 / 3.035 / 9.712 USD**. Khi tăng gấp đôi cả ba mức CPM, chi tiêu cơ sở thành 6.070 USD. Cả ba mức reach giữ nguyên. Đọc lại bản ghi trả về mặc định 3.035 USD.
- Tìm kiếm nội bộ thị trường Việt Nam trả 8/8 kết quả có kịch bản ngay trong phản hồi tìm kiếm. Hai nhóm trên và trang tìm kiếm kiểm tra các đường đọc khách hàng; không suy rộng tỷ lệ này cho toàn kho.

Kiểm tra trình duyệt trên website production bằng Chromium 1.440 px và WebKit 390 px gồm Card, bảng chi tiết hai quảng cáo VN/PL, ưu tiên reach do nguồn công bố, phương pháp, thay đổi CPM và khôi phục mặc định. Lượt kiểm tra bản ghi đã lưu chặn yêu cầu enrichment tại trình duyệt. Bộ hồi quy bố cục riêng chạy 14 kích thước/trình duyệt trên bản build production.

Full pytest có 1.296 kiểm thử đạt, gồm 138 integration PostgreSQL và 1.158 unit. Frontend có 33 kiểm thử đạt, đã chạy TypeScript, ESLint và build Docker cho frontend/backend. Ruff, Mypy theo phạm vi, khởi động offline, kiểm tra phụ thuộc và quét secrets đều đạt. Triển khai các container dùng image ứng dụng trên hạ tầng ADS Search hiện có.

## Chuẩn hóa nội dung Customer Frontend — 05/12/2026

Đổi đúng ba chuỗi trong `frontend/src/components/ads/AdDeliveryScenario.tsx`: “Chi tiêu mô phỏng” thành “Chi tiêu”, “Tiếp cận mô phỏng” thành “Tiếp cận” và dòng lưu ý thành “Ước tính theo giả định, chưa được kiểm chứng.”. Trang chủ và kết quả tìm kiếm dùng `AdCardV2`; quảng cáo đã lưu dùng `AdCard`; trang chi tiết và cửa sổ chi tiết dùng `AdDetailEstimateOverview`. Tất cả cùng sử dụng component đã sửa. Nội dung phương pháp, giả định, nguồn tham chiếu và thao tác mở/đóng cửa sổ thông tin tại biểu tượng Info được giữ nguyên.

Đối chiếu với source trước sửa xác nhận runtime chỉ khác ba chuỗi hiển thị: không sửa class/CSS, bố cục, định dạng số, công thức, tham số, dữ liệu API hoặc hành vi. Không sửa backend, Admin, database, migration hay cấu hình production; không thêm tính năng. Hồi quy Card/Detail hiện có bổ sung kiểm tra nhãn và dòng lưu ý mới, giữ các kiểm tra số liệu, nguồn và phương pháp.

- TypeScript, ESLint và Vitest: **34/34 đạt**. Docker build production frontend đạt.
- Full pytest offline cuối: **1.190 passed, 106 skipped**, một cảnh báo Starlette/httpx có sẵn. Không cấu hình PostgreSQL test, không dùng Neon cho test. Lần đầu chạy cùng Docker build có một lỗi thời điểm kiểm tra tiến trình con trong `test_process_group_kills_descendants`; chạy riêng đạt, full suite chạy lại đạt mà không sửa backend/test Python.
- `verify_offline.sh --backend-only`: **89 OpenAPI paths**, **289 module**, không chu trình hoặc vi phạm ranh giới; **591 tracked files**, không phát hiện secrets.
- Chỉ triển khai frontend bằng `up -d --no-deps --no-build --wait frontend`, image `toolnet/ads-search-frontend:customer-metric-copy-20261205` (image ID được xác minh bằng `docker image inspect` và container `Image`: `sha256:ba5ac7345957b4991275ae5a37edfaba791ea58da26db1890d2e00f798e1d737`). Cả sáu container production healthy; ID, image và thời điểm khởi động của năm container còn lại giữ nguyên. Giữ image frontend trước đó `toolnet/ads-search-frontend:ui-estimated-performance-final` để có thể rollback.
- HTTPS công khai `/`, `/login`, `/api/v1/health` và `/api/v1/ready` trả **HTTP 200** qua curl với browser User-Agent.
- Trình duyệt trên chính domain production: **8/8 trường hợp đạt** (bốn khu vực × Chromium 1.440 px/WebKit 390 px). Nhãn, lưu ý, số cơ sở và khoảng Min–Max đúng; không tràn ngang. Trang chi tiết mở được phương pháp, giả định, nguồn tham chiếu và trả focus về nút Info sau khi đóng. Đã xem ảnh trang chủ desktop, chi tiết mobile và cửa sổ phương pháp mobile. API được chặn và trả fixture tại trình duyệt, không gửi tìm kiếm, enrichment, lưu yêu thích hay ghi dữ liệu thật. Đây là nghiệm thu nội dung trên bundle production bằng fixture, không phải nghiệm thu dữ liệu quảng cáo live hoặc iPhone vật lý.
- WebKit ghi nhận sáu cảnh báo access-control của Next.js RSC prefetch khi điều hướng sang trang chi tiết. Các phép kiểm tra nội dung, giá trị, bố cục và mở/đóng thông tin đều đạt; cảnh báo prefetch được ghi riêng, không sửa ngoài phạm vi nội dung hiển thị.

Commit `5414583` (`fix(frontend): standardize spend and reach display copy`) đã push `origin/main`, gồm component, hồi quy hiện có, báo cáo này và `MASTER_PLAN.md`. Báo cáo sau đó đối chiếu lại image ID runtime với `docker inspect`, phân biệt với config digest trong log build. Không đưa fixture nghiệm thu, ảnh, log hoặc trạng thái container vào Git. Giữ nguyên 19 TASK chính, yêu cầu v0.3, TASK 04 IN PROGRESS và SePay DEFERRED.

## Gỡ dòng lưu ý theo yêu cầu bổ sung — 05/12/2026

Theo chỉ đạo bổ sung, xóa hoàn toàn đoạn hiển thị “Ước tính theo giả định, chưa được kiểm chứng.” trong `AdDeliveryScenario`. Thay đổi này áp dụng đồng nhất trên trang chủ, kết quả tìm kiếm, quảng cáo đã lưu và chi tiết quảng cáo thông qua component dùng chung. Nội dung phương pháp, giả định và nguồn tham chiếu vẫn có trong cửa sổ thông tin tại biểu tượng Info; nhãn Chi tiêu/Tiếp cận giữ nguyên.

Đối chiếu byte với source trước sửa xác nhận runtime chỉ xóa một đoạn `<p>`, không thay CSS/class còn lại, công thức, định dạng số, dữ liệu, API, backend, Admin hoặc database. Hai assertion hiện có trên Card/Detail được đổi thành kiểm tra dòng đã bị xóa; giữ kiểm tra giá trị, khoảng và mở/đóng thông tin. Không thêm tính năng hoặc migration.

- TypeScript, ESLint, Vitest **34/34** và Docker production build đạt. Full pytest offline chạy sau build: **1.190 passed, 106 skipped**, một cảnh báo Starlette/httpx có sẵn; integration cần PostgreSQL test được bỏ qua, không dùng Neon. Startup/DAG: **89 OpenAPI paths, 289 module**, không chu trình/vi phạm ranh giới; scan **591 tracked files**, không phát hiện secrets.
- Chỉ recreate frontend bằng `--no-deps --no-build --wait`, image `toolnet/ads-search-frontend:customer-metric-copy-no-note-20261205`. Image ID runtime khớp bản build: `sha256:17f691e7ff4fdaed1ba6bccac6c2a70ce9dceae0ff89b6afac4949ace8c45e26`. Cả sáu container production healthy; năm container khác giữ nguyên ID, image và thời điểm khởi động. Image trước đó vẫn được giữ để rollback.
- Trên domain production, **8/8 trường hợp đạt**: trang chủ, tìm kiếm, đã lưu và chi tiết × Chromium 1.440 px/WebKit 390 px. Dòng lưu ý không còn; nhãn, số cơ sở, khoảng giá trị và thao tác mở/đóng phương pháp vẫn đúng, không tràn ngang. Đã xem ảnh chi tiết mobile. API được chặn và trả fixture ngay tại trình duyệt, không gửi tìm kiếm/enrichment/lưu yêu thích thật hoặc ghi database. WebKit vẫn ghi nhận cảnh báo RSC prefetch access-control được phân biệt với kết quả nghiệm thu nội dung.
- HTTPS công khai `/`, `/login`, `/api/v1/health` và `/api/v1/ready`: **HTTP 200**. Git chỉ gồm component, hai assertion hiện có và hai tài liệu; không đưa ảnh, fixture nghiệm thu, log hoặc runtime vào repository.
