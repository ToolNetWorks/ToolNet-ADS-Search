# Customer Task 02 — Chi tiêu, tiếp cận và độ đầy đủ của số liệu

Ngày kiểm tra 05/12/2026, giờ UTC. Điểm xuất phát của ADS Search là `9042a30`. Nhánh này đã chứa hotfix mobile `a147d68`, test cô lập DB `b224191` và pagination `67ace6e`. `d969984` thuộc kho ToolNet ADS API. Phạm vi sửa nằm trong ADS Search, ở luồng số liệu dành cho khách hàng.

## Ba nguồn được kiểm tra trực tiếp

| Nguồn, đường truy cập | Kết quả đọc ngày 05/12 |
|---|---|
| Crawl Ads HTTP, một Details sau khi provider kiểm tra readiness | Library ID `1421805025660719`, thị trường truy vấn VN. EU Reach 3, gồm ES 1 và FR 2. UK Reach và spend null, currency rỗng, `impressions_with_index.impressions_text` null. |
| Meta Official, hai GET Ads Archive, grant PL, Page `272543695938976`, tối đa 3 dòng | Library ID `906379662520264` có EU 16, UK thiếu. `2374211746649002` có EU 13, UK 2. `1888975272553116` có EU 57, UK 6. Cả ba thiếu chi tiêu, impressions, CPM, frequency và Global Reach. Lần đọc lại cùng ba ID lúc 14:45 UTC kiểm tra trực tiếp JSON trước bước mapping. Cả ba đều vắng các khóa spend, currency và impressions. EU lần lượt là 16, 15, 57; UK vẫn thiếu, 2, 6. Reach của ID thứ hai tăng từ 13 ở lần đầu lúc 14:24 UTC lên 15. |
| Gateway client, một POST Details cache-only, VN, cùng ID với Crawl | Cache trả đúng quảng cáo với EU Reach 3. Spend, impressions, CPM, frequency, UK và Global Reach đều null. Không gửi yêu cầu Gateway LIVE để điền những trường này. |

Source policy thực tế trên backend, Collector và Tracker trùng nhau. Crawl được phép ở VN trong 1 ngày, Meta Official ở PL trong 1 ngày, ToolzerHub qua Gateway ở VN trong 30 ngày. Một observation PL do Gateway cung cấp có quyền hiển thị riêng theo ID. Không có grant để chạy truy vấn thị trường GB hoặc VN qua Meta Official. Chi phí tính tiền bởi nhà cung cấp chưa được đo.

## Dữ liệu đi đâu và vì sao thiếu

| Công đoạn | Bằng chứng và xử lý |
|---|---|
| Chuẩn hóa provider | Adapter Crawl trước đây chỉ nhận impressions dạng chuỗi trực tiếp. Dạng object thực tế làm rơi chuỗi con. Adapter đọc `impressions_text`, chỉ dùng số lượng hoặc khoảng nguồn công bố. Index xếp hạng không phải impressions. Gateway hỗ trợ `spend_text` và `impressions_text`. Cận trống được giữ nguyên. |
| Hợp nhất | Khóa Library ID + Page ID và thứ tự ưu tiên nguồn hiện hữu được giữ. Phần bổ sung chuyển cả chủ sở hữu và provenance của trường. Không ghép hai nửa khoảng chi tiêu từ hai nguồn. Một tổng phân phối được gắn nhãn VN hoặc global mới có thể vào trường tương ứng. Không cộng các vùng hay các ô nhân khẩu học để tạo tổng. |
| Collector và Neon | Tại 14:23 UTC, có 1.180 observation Crawl trên 113 ad, 21 Meta trên 20 ad, 239 Gateway trên 65 ad. Cả ba nhóm có 0 dòng có cận dưới impressions. Hai bảng metric evidence và analytics đều rỗng. Trong JSON minh bạch, Meta có EU trên 20 ad, UK trên 15 ad. Crawl có EU trên một ad. Bảng evidence so quyền theo **địa lý của chỉ số** nên grant PL hoặc VN không ghi EU/UK như evidence quốc gia. Các tổng vùng được hiển thị từ observation đã cấp quyền. Phát hiện thêm ở đường thu kết quả song song: trước đây quảng cáo đã có ID nội bộ bị bỏ qua, các ad mới bị gom vào một provider hiển thị. Collector nay nhận batch từ từng phản hồi nguồn gốc, kiểm tra đúng cặp Library ID/Page ID, tách theo chủ sở hữu trường và giữ thời điểm quan sát khi đọc cache. Kiểm thử PostgreSQL đọc lại UK Reach bằng 0 của nguồn thứ hai và kiểm tra độc lập hai thời điểm hết hạn. Không backfill Neon. |
| Quyền và thời hạn | Dữ liệu phục vụ thẻ, detail và lịch sử Reach kiểm tra quyền nguồn. Khi hai lần thu thập cách nhau, lần mới không gia hạn giá trị cũ trong đường đọc observation. Cận thời hạn cho evidence mới lấy theo ngày quan sát và giới hạn batch. Đối chiếu lại lúc 14:59 UTC trên Neon có 1.465 observation và 344 tracking snapshot gắn với source row. Theo TTL riêng của từng observation/snapshot và ngày hết hạn source row, cả hai phép đếm quá hạn đều bằng 0 ở cả ba nguồn. Một source row Crawl cũ không có số ngày trong metadata; đường đọc dùng expiry và last-seen của source. Tracker có bật cleanup và log một lượt thực thi với 0 ad, 0 observation, 0 source hết hạn bị xóa. Bộ cleanup hiện hành xử lý khi grant/source row hết hạn hoặc bị thu hồi. Đường đọc đã loại observation hết hạn riêng bên trong một source còn hoạt động. Chưa xác nhận xóa vật lý từng observation cũ nếu cùng source tiếp tục được làm mới. Việc xác minh phần này cần theo dõi một chu kỳ TTL hoặc rà soát dry-run theo thời điểm của từng observation; phiên này không chạy purge trên Neon. |
| Scheduler, Tracker và Scoring Engine | Hai tiến trình có heartbeat. Collector nhận việc theo nhu cầu. `ADS_SYNC_AUTO_ENABLED=false` nên Tracker không phát sinh lượt lấy Page tự động. Chấm điểm dữ liệu đã lưu vẫn chạy. Có 176 bản ghi score, cả 176 ở `INSUFFICIENT_DATA`, 0 có Burst hoặc Scaling. Có 207 snapshot Crawl trên 2 ngày UTC, 20 Meta trên 1 ngày, 98 Gateway trên 4 ngày. Đây là số ngày của toàn nguồn. Điều kiện theo từng ad/ngữ cảnh còn chặt hơn: hai cửa sổ 7 ngày, tối thiểu 3 ngày ngữ cảnh hiện tại, 2 ngày nền, 1 ngày hiện tại của ad và tổng độ phủ 35%. 134/176 bản ghi cùng thiếu độ phủ cả hai cửa sổ và tổng độ phủ. Không hạ ngưỡng, kéo dài grant hay bật job gọi nguồn. |
| Analytics và API | Kết quả upstream mới trước đây khởi tạo `AdAnalytics()`. Chi tiết cũ chỉ đưa EU vào danh sách bằng chứng, gán kỳ từ ngày chạy và nguồn từ provider hiển thị. Bây giờ luồng trả kết quả sử dụng cùng phép chiếu analytics cho bằng chứng thật, với UK, EU, VN và global tách phạm vi. Một trường có thể hiển thị từ nguồn dù thiếu kỳ đo để đưa vào phép tính. Giá trị 0 được giữ. |
| Frontend | Thẻ ưu tiên số nguồn đã công bố. Detail tách chi tiêu nguồn, số ước tính và các phạm vi Reach; bảng chỉ số hiển thị thấp/cơ sở/cao và mức tin cậy khi có ước tính. Không thay CSS hoặc bố cục điều hướng. |

## Benchmark và điều kiện để ra số

Trang 28 của tài liệu PQC có ba chiến dịch tin nhắn cho cùng một nhà hàng Mai Châu tại Đà Nẵng. Kỳ gốc từ 10/04 đến 01/07/2025. Ba bộ (chi VND, impressions, reach) là (4.317.580, 66.339, 59.732), (1.792.389, 20.699, 17.851), (1.185.484, 16.393, 13.821). Chúng khớp phương pháp trong registry khi lấy tổng chi / tổng impressions × 1.000 và tổng impressions / tổng reach của ba chiến dịch. CPM thấp/cơ sở/cao là 65.083,59 / 70.534,49 / 86.593,02 VND. Tần suất là 1,110611 / 1,131581 / 1,186094. Độ tin cậy của registry ở mức thấp. Kỳ hiệu lực nội bộ 30/11/2026–01/03/2027 không làm mẫu năm 2025 thành quan sát thị trường năm 2026. [Bảng số liệu PQC](https://pqcdigital.vn/wp-content/uploads/2025/07/profile-pqc-digital.pdf#page=28)

Registry cũng có cặp CPM/tần suất “Thịt đặc sản / F&B” đánh dấu verified với mô tả nội bộ, thiếu mẫu và ngày quan sát. Ước tính chi phí/tiếp cận đối thủ chỉ xét CPM/tần suất quan sát có mẫu, nguồn, phương pháp và thời gian. Registry tiếp tục so thị trường, kỳ hiệu lực, nền tảng, vị trí, ngành, mục tiêu, định dạng và đồng tiền phù hợp. Không có cặp CPM/tần suất EU/UK trong registry đã kiểm tra.

Để tính spend cần chi tiêu nguồn hoặc impressions thực và CPM tương thích. Để tính reach cần reach thực hoặc impressions và tần suất tương thích. Có thể suy ra impressions từ reach và tần suất cùng phạm vi. Mỗi phép tính cần cùng nguồn, cùng địa lý và kỳ đo xác định. Cần bổ sung báo cáo phân phối cấp quảng cáo có quyền sử dụng, có Library ID, kỳ đo, thị trường, đơn vị, đồng tiền cho chỉ số tiền tệ và phân loại chiến dịch phù hợp. Đối với một benchmark mới, cần ghi nguồn quan sát, ngày, mẫu, cách đo và độ tin cậy. Khoảng kịch bản không phải khoảng tin cậy thống kê. Số ngày chạy, số mẫu quảng cáo và potential audience không cung cấp đủ dữ liệu để tính chi tiêu.

Nếu chủ tài khoản quảng cáo đồng ý, có thể dùng bản xuất Ads Manager cấp quảng cáo hoặc báo cáo Ads Insights của tài khoản có quyền `ads_read`. Cần đối soát ad ID trong tài khoản với Library ID, lấy cùng kỳ, địa lý, tiền tệ và giữ ngày trích xuất. Dùng dữ liệu đã được cấp quyền để hiệu chỉnh CPM và frequency riêng cho từng thị trường/ngành/mục tiêu. Với quảng cáo đối thủ chỉ có Library ID công khai, đầu vào còn phụ thuộc dữ liệu nguồn công bố. Phiên này không truy cập tài khoản quảng cáo riêng. [Tài liệu Ads Insights của Meta](https://developers.facebook.com/docs/marketing-api/insights/v9.0)

## Mẫu đối chiếu production

Mẫu cố định chọn từ observation còn hạn, ưu tiên ad có UK/EU để kiểm tra đúng phạm vi, sau đó theo thời điểm. Sáu ID PL: `1205025372183884`, `1093975873649277`, `1162309069533431`, `1807151608077934`, `1155456097103412`, `1685215946378427`. Sáu ID VN: `1421805025660719`, `2602836620199614`, `1136103275461971`, `1118787104235171`, `2298058603967248`, `3261695054023837`. Mỗi nhóm được đếm theo Library ID riêng biệt. Mẫu này không đại diện tỷ lệ toàn kho.

Bảng đếm trường có giá trị ở API detail. Mỗi ô ghi trước → sau. Giá trị 0 thực do nguồn cung cấp được tính là có dữ liệu. Trong bảng này, mẫu không có giá trị 0 thực.

| Trường | VN, 6 ad | PL, 6 ad | Tổng, 12 ad |
|---|---:|---:|---:|
| Chi tiêu do nguồn công bố, cận dưới | 0 → 0% | 0 → 0% | 0 → 0% |
| Chi tiêu do nguồn công bố, cận trên | 0 → 0% | 0 → 0% | 0 → 0% |
| EU Reach công bố và nguồn trong analytics | 16,7 → 16,7% | 100 → 100% | 58,3 → 58,3% |
| UK Reach công bố ở detail | 0 → 0% | 100 → 100% | 50 → 50% |
| UK Reach có nguồn trong `analytics.source_metrics` | 0 → 0% | 0 → 100% | **0 → 50%** |
| VN Reach công bố | 0 → 0% | 0 → 0% | 0 → 0% |
| Global Reach công bố | 0 → 0% | 0 → 0% | 0 → 0% |
| Impressions công bố | 0 → 0% | 0 → 0% | 0 → 0% |
| Frequency công bố | 0 → 0% | 0 → 0% | 0 → 0% |
| CPM công bố | 0 → 0% | 0 → 0% | 0 → 0% |
| Chi tiêu ước tính | 0 → 0% | 0 → 0% | 0 → 0% |
| Reach ước tính | 0 → 0% | 0 → 0% | 0 → 0% |
| Impressions ước tính | 0 → 0% | 0 → 0% | 0 → 0% |
| Frequency ước tính | 0 → 0% | 0 → 0% | 0 → 0% |
| CPM ước tính | 0 → 0% | 0 → 0% | 0 → 0% |
| Burst Index | 0 → 0% | 0 → 0% | 0 → 0% |
| Scaling Score | 0 → 0% | 0 → 0% | 0 → 0% |
| Khoảng số và độ tin cậy của ước tính spend/reach khả dụng | 0 → 0% | 0 → 0% | 0 → 0% |

Ví dụ sau triển khai, ad VN `1421805025660719` hiển thị EU 3, UK/VN/Global chưa có dữ liệu. Ad PL `1205025372183884` hiển thị EU 24 và UK 6, VN/Global chưa có dữ liệu. Việc sửa mapping phục hồi sáu trường UK trong analytics vốn đã có bằng chứng nguồn trước đó. Chưa thể đánh giá sai số ước tính trên mẫu này vì thiếu số chi, impressions và số đối chứng cùng phạm vi.

## Xác minh và vận hành

Luồng chi tiết công khai dùng tài khoản khách hàng kiểm thử đã được cấp quyền. Browser thực hiện enrichment ở chế độ cache-only trong lần nghiệm thu để kiểm soát quota. Đã đợi cả enrichment, dữ liệu lịch sử và giao diện ổn định rồi đối chiếu số hiển thị với API. Mobile CSS giữ nguyên. Build từ các file được Git quản lý, không có cấu hình production trong build context. Rolling update giới hạn backend, collector, tracker và customer frontend. Không đổi cấu hình Scheduler, grant, quota, Admin hoặc schema. Neon vẫn ở `c3e8f1a4b902`.


Kiểm tra trên production sau rollout:

- Với cùng 12 ID, truy vấn API lần cuối trả lại đúng toàn bộ số liệu và nguồn theo bảng trên. Trên Chromium 1440 px và WebKit 390 px, bốn lượt mở ad VN/PL hiển thị đúng EU, UK và trạng thái thiếu VN/Global, spend, estimated reach. Enrichment báo 0 Crawl và 0 Gateway ở cả bốn lượt. Các kiểm tra bố cục riêng đạt 14/14 trên Chromium/WebKit từ 375 đến 1920 px. Kiểm tra bố cục dùng phản hồi mô phỏng cô lập, không dùng để đo tỷ lệ quảng cáo thật.
- Các container backend, Collector và Tracker chạy image `spend-reach-c02-r2` (`6571224dea9b`). Cả 19 file backend thay đổi khớp SHA-256 với mã triển khai trên cả ba container. Customer frontend chạy image `spend-reach-c02-final` (`249dca962b4a`). Sáu service production healthy, readiness có kết nối database. Các lượt kiểm tra trực tiếp giữ nguyên giới hạn truy cập nguồn.
- TypeScript, ESLint, 32/32 Vitest, Docker build, Ruff, Mypy, startup offline và đồ thị 288 module với 0 vòng phụ thuộc đều đạt. Đã so các trường nguyên bản của một nguồn và dữ liệu tổng hợp của nguồn khác có giá trị xung đột. Kiểm thử hồi quy phát hiện trường EU nguồn phụ có thể được tái tạo từ danh sách vùng và ghi đè EU của nguồn chính. Bản triển khai cuối loại tổng thuộc nguồn khác ở bước tách dữ liệu trước khi lưu, vẫn giữ các ô nhân khẩu học có nguồn.
- Full pytest cuối trên PostgreSQL 17 loopback mới và source đã đối chiếu với production đạt **1.292 passed, 0 skipped** trong 184,97 giây, gồm 1.154 unit và **138 integration** (giữ 136 test trước đó và thêm hai ca hồi quy). Có một cảnh báo deprecation của Starlette TestClient. Một lần thử lại trên DB test còn dữ liệu từ lượt bị ngắt đã được loại khỏi kết quả. Không chạy kiểm thử tích hợp trên Neon.
