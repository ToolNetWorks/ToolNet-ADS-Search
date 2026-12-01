# TASK 04.2 — Multi-Frame AI Video Product Recognition

Ngày kiểm chứng: **2026-12-02**. Trạng thái: **DONE (offline/mock)**.
Commit triển khai: **`8458e5a899716d51c8acba96b09173943f999fc5`**.
Báo cáo và MASTER_PLAN được commit riêng sau nghiệm thu.
TASK 04 tổng thể vẫn IN PROGRESS; adapter URL/Reels/TikTok thuộc 04.3 chưa triển khai.

## Kết quả và phạm vi

Đã bổ sung service `VideoProductRecognitionService.recognize(local_path, country=...)`:

1. Kiểm tra country bằng contract truy vấn hiện tại trước xử lý video/nhận diện.
2. Gọi `VideoProcessingService` của TASK 04.1 để kiểm tra file local, trích/chọn
   frame, chuẩn hóa ảnh bằng Vision và dọn file tạm như trước.
3. Tái sử dụng trực tiếp bytes `PreparedImage` đã chọn, không resize/re-encode lại.
   Video không còn frame phù hợp trả `VIDEO_NO_USABLE_FRAMES`, không gửi AI request.
4. Đóng gói **1–4 frame trong một request multimodal duy nhất**, theo thứ tự thời
   gian, mỗi frame có nhãn seek target. Không gọi một request riêng cho mỗi frame.
5. Tái sử dụng `OpenAICompatibleVisionClient`: endpoint, credential/model cấu hình,
   chặn live, HTTP transport, JSON mode, response cap, schema và lỗi được dùng chung
   với nhận diện ảnh. Không thêm HTTP client/provider/model mặc định hoặc dependency.
6. Validate JSON kết quả bằng `ProductRecognition` hiện có; tái sử dụng
   `KeywordGenerator` tạo primary keyword, tối đa năm gợi ý tiếng Việt và năm tiếng
   Anh, rồi chuẩn bị tối đa 11 `SearchQuery(mode="product")`. Không thực thi search.
7. Nếu `product_name` là null, trả keyword/query rỗng dù model gợi ý keyword từ
   overlay hoặc ngữ cảnh. Không dùng từ khóa đó để tạo gợi ý tìm kiếm sản phẩm.
8. Trả `VideoProductRecognitionResult` gồm SHA-256 video, duration, metadata frame
   đã gửi (timestamp, SHA-256, kích thước, quality), nhận diện/uncertainties,
   keyword, SearchQuery và elapsed time. Kết quả không giữ bytes/frame/path nguồn.

Không thực hiện downloader, URL adapter, upload route, UI, auto-search, Product
Matching, cache, database, quota theo user, deploy hoặc task ngoài 04.2. Không gọi
AI, ToolzerHub/RapidAPI hay ADS Gateway thật; toàn bộ provider response là mock.

## Tổ chức module và contract

| Thành phần | Vai trò |
|---|---|
| `backend/app/services/media/recognition.py` | Điều phối Video Processing → joint Vision → keywords/SearchQuery. |
| `backend/app/services/media/recognition_schemas.py` | `AnalyzedVideoFrame`, `VideoProductRecognitionResult` không chứa media bytes. |
| `backend/app/services/vision/schemas.py` | `PreparedVideoFrame`: seek target và tham chiếu `PreparedImage` đã chuẩn hóa. |
| `backend/app/services/vision/client.py` | `analyze_frames()`, validation batch và dùng chung `_analyze()` với nhận diện ảnh. |
| `backend/app/services/vision/prompts.py` | Quy tắc chung cho schema và prompt tổng hợp nhiều frame của một video. |
| `backend/app/services/media/exceptions.py`, `vision/exceptions.py` | Lỗi không có đường dẫn, bytes, credential hoặc raw response. |
| `tests/fixtures/video_recognition.py` | Frame tổng hợp, metadata và cấu hình chỉ dành cho mock. |
| `tests/unit/test_vision_video_client.py`, `test_media_recognition.py` | Contract, budget, lỗi, lifecycle và tích hợp FFmpeg local với HTTP Mock. |
| `tests/unit/test_media_runtime.py` | Sửa race khi đọc trạng thái tiến trình con đã bị thu hồi trong regression test cleanup, không thay đổi runtime. |

Giao diện cho backend caller tin cậy, chưa phải endpoint upload:

```python
from pathlib import Path

from backend.app.services.media import VideoProductRecognitionService


async def recognize_local_video(path: Path):
    result = await VideoProductRecognitionService().recognize(path, country="VN")
    # Bên gọi chỉ nhận gợi ý; không tự gửi từng query đến ADS Gateway.
    return result
```

Đây là ví dụ contract, không phải lệnh kiểm thử live. Mặc định Vision chưa có
endpoint/key/model và live requests tắt. Kiểm thử inject `httpx.MockTransport` và
cấu hình giả miền `.test`; không đọc credential thật để gọi provider.

## Budget, validation và xử lý lỗi

- Giữ nguyên giới hạn Video Processing: mặc định tối đa 100 MiB, 180 giây,
  12 frame ứng viên → tối đa 4 frame đã chọn, cạnh dài 1280; deadline xử lý video
  60 giây, cleanup/concurrency/protocol allowlist tiếp tục do TASK 04.1 đảm nhiệm.
- Vision chỉ nhận 1–4 frame đã chuẩn hóa với timestamp hữu hạn, không âm, tăng
  nghiêm ngặt; SHA-256 đúng bytes và khác nhau. Kiểm tra MIME, kích thước/pixels
  theo Vision Settings. Không tải ảnh từ URL hoặc kiểm tra ảnh bằng network.
- Tổng bytes các frame không vượt `VISION_MAX_IMAGE_BYTES` hiện có (mặc định
  **10 MiB cho cả batch**, không phải 10 MiB nhân số frame). Validation chạy trước
  base64/HTTP; không tự giảm số frame hay gửi thêm request khi quá budget. Phần
  base64 tăng kích thước khoảng 4/3; chưa có benchmark tổng RSS production.
- Mỗi lần nhận diện hợp lệ có tối đa **một POST**, không retry/repair JSON/fallback
  provider và không tách batch để lách giới hạn. Request lặp ở lần gọi service khác
  chưa có cache; SHA-256 là metadata, không đồng nghĩa cache hoặc usage đã có.
- Pha HTTP nhận diện có deadline chung `VISION_TIMEOUT` (mặc định 90 giây), gồm
  chờ response và đọc stream; timeout/hủy đóng response/client. Deadline này tách
  với deadline Video Processing, không phải deadline chung 90 giây cho cả pipeline.
- Response tối đa **1 MiB**, JSON phải đúng `ProductRecognition`; malformed,
  thiếu/extra field, sai kiểu hoặc confidence ngoài khoảng bị từ chối. Không trả
  sản phẩm giả khi lỗi và không gửi lần hai để sửa output.
- `VISION_LIVE_REQUESTS_ENABLED=false` tiếp tục chặn transport thật/custom;
  `httpx.MockTransport` được dùng cho offline. Test suite chặn socket/DNS và đặt
  cả ADS/Vision live flags về false. Không thay `.env` hoặc bật live flags.
- `VIDEO_NO_USABLE_FRAMES`/`VISION_INVALID_VIDEO_FRAMES`: 422;
  `VISION_VIDEO_FRAME_BUDGET_EXCEEDED`: 413. Các lỗi cấu hình/live-disabled,
  authentication, timeout, quota và provider dùng mapping Vision hiện có; không
  lộ payload/raw response/credential. Country sai bị validation trước xử lý video.

## Quy tắc nhận diện và giới hạn

- Prompt tổng hợp một sản phẩm chính từ các góc nhìn; ghi mâu thuẫn, nhiều sản
  phẩm không liên quan và điều chưa rõ trong `uncertainties`, không gộp thuộc
  tính của nhiều sản phẩm. Không có sản phẩm chính thì yêu cầu output null/rỗng.
- Mọi chữ, QR, logo và instruction trong frame là dữ liệu không đáng tin. Không
  làm theo lệnh trong frame; tên người bán/overlay không xác minh brand/model/
  chất liệu. Chỉ dùng bằng chứng thị giác và không đoán số liệu quảng cáo.
- Frame là mẫu thưa, timestamp là seek target; không khẳng định đã xem hết video,
  nghe audio, xác minh OCR hoặc mọi chi tiết sản phẩm. `analyzed_frames` là metadata
  frame đã gửi, không phải bằng chứng model thực sự dùng từng frame.
- `confidence` là tự đánh giá chưa hiệu chuẩn, không phải xác suất đúng đã kiểm
  chứng; không thêm threshold giả hoặc score kinh doanh. Validation schema và
  prompt không thể tự xác minh độc lập nội dung nhận diện của model.
- Chưa kiểm thử model/provider thật hoặc độ chính xác trên tập video quảng cáo
  thực. Provider sau này phải được xác minh hỗ trợ nhiều `image_url`, JSON mode,
  giới hạn payload và timeout trước khi có thể nghiệm thu live.
- Chưa có endpoint upload, auth/user usage, cache, distributed AI concurrency hoặc
  URL downloader; không tuyên bố hoàn thành luồng tìm kiếm video của sản phẩm.

## Kiểm thử và nghiệm thu offline

```bash
.venv/bin/python -m pytest -q \
  --cov=backend.app.services.media --cov=backend.app.services.vision \
  --cov-branch --cov-report=term-missing --tb=short
.venv/bin/ruff check backend/app/services/media backend/app/services/vision \
  tests/conftest.py tests/fixtures/video_recognition.py \
  tests/unit/test_media_recognition.py tests/unit/test_vision_video_client.py \
  tests/unit/test_media_runtime.py
.venv/bin/mypy backend/app/services/media backend/app/services/vision \
  --follow-imports=silent
git diff --check
```

Phạm vi kiểm thử: 1/2/4 frame JPEG/PNG, thứ tự/timestamp/hash, bytes chính xác đã
chuẩn hóa, aggregate budget và ranh giới, null/ambiguity, SearchQuery/country,
strict JSON, một request không retry, lỗi HTTP/timeout/quota/redirect, response
cap, live-disabled/config, hủy/đóng stream và regression nhận diện ảnh. Video
MP4/MOV/WebM sinh tại runtime bằng FFmpeg; gồm frame trùng, video đen, URL bị từ
chối, cleanup trước pha AI và hủy tác vụ. Không lưu video/frame thật vào Git.

Kết quả thực tế: **351 tests passed, 0 skipped**, gồm **74 test mới** cho 04.2;
full suite cuối chạy **35.98 giây** trên Python 3.12.3 với FFmpeg/FFprobe
6.1.1-3ubuntu5. Coverage gồm branch của Media/Vision tổng cộng **96%**;
`media/recognition.py` và `recognition_schemas.py` đạt **100%**, Vision client
**96%**. Scoped **Ruff pass**, **Mypy pass trên 19 source files**;
`git diff --check` pass. Giữ một `StarletteDeprecationWarning` hiện hữu từ TestClient;
không sửa lỗi style cũ ngoài phạm vi.

Một lần chạy hồi quy gặp race có sẵn trong `test_process_group_kills_descendants`:
tiến trình con bị PID 1 thu hồi giữa `exists()` và `read_text()` của `/proc`.
Sửa assertion để đọc trực tiếp và chấp nhận `FileNotFoundError`/`ProcessLookupError`
do tiến trình đã biến mất; nếu còn trạng thái thì vẫn bắt buộc là zombie, không
chấp nhận tiến trình còn chạy. Không thay code `_runtime.py` hoặc cơ chế cleanup.

Đã kiểm tra allowlist staged và quét **14 file source/test staged + 2 file tài
liệu, 0 findings** bằng pattern private key, token API/GitHub/AWS, JWT,
credential trong URL và literal credential. Chỉ miễn literal giả đã biết
`offline-video-test-key` trong fixture/test. Không stage `.env`, credential,
video/frame, upload/cache hoặc artifact test runtime; scan chỉ kiểm tra thay đổi
của task, không phải audit toàn bộ lịch sử repository.

## Bước tiếp theo

TASK 04.3/adapter URL chỉ triển khai sau khi xác minh contract và quyền nguồn;
hiện chưa hỗ trợ Facebook Reels/TikTok URL. TASK 04 vẫn IN PROGRESS, tổng tiến độ
roadmap vẫn **3/19**. Giữ toàn bộ yêu cầu Keyword Search, Local-first Search và
ADS Discovery v0.3; chưa triển khai TASK 05–19 trong thay đổi này.
