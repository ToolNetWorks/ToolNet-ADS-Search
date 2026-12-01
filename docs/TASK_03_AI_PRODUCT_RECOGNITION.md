# TASK 03 — AI Product Recognition

## Kết quả

Đã bổ sung pipeline nhận diện sản phẩm từ **bytes ảnh do bên gọi cung cấp**:

1. Kiểm tra kích thước và giải mã ảnh JPEG, PNG hoặc WebP từ nội dung file.
2. Áp dụng EXIF orientation, giữ tỷ lệ và giới hạn cạnh ảnh tối đa 1600 px.
3. Xóa metadata, chuẩn hóa ảnh trong bộ nhớ và tính SHA-256 cho ảnh chuẩn hóa.
4. Gửi tối đa một request multimodal đến endpoint OpenAI-compatible được cấu hình.
5. Xác thực JSON trả về bằng schema Pydantic nghiêm ngặt.
6. Tạo tối đa năm từ khóa thay thế mỗi ngôn ngữ và chuyển các từ khóa hữu ích
   thành `SearchQuery` hiện có. **Không tự gọi ADS Search**.

Không có provider hoặc model AI mặc định. `VISION_API_BASE_URL`, `VISION_API_KEY`
và `VISION_MODEL` để trống; `VISION_LIVE_REQUESTS_ENABLED=false` mặc định.
Client từ chối transport thật khi live requests bị tắt; HTTP Mock được phép.
Không retry, không gọi ADS API, không lưu ảnh vĩnh viễn và không log ảnh/base64
hoặc raw response AI.

## Tổ chức source

- `backend/app/services/vision/service.py`: điều phối preprocess → một lần nhận diện
  → keywords → các `SearchQuery` đã chuẩn bị.
- `client.py`: adapter OpenAI-compatible, input ảnh `data:` multimodal,
  `response_format=json_object`, timeout, response cap 1 MiB và lỗi đã sanitize.
- `schemas.py`: upload in-memory, output nhận diện nghiêm ngặt, keywords,
  `PreparedImage` và response với SHA-256.
- `preprocessor.py`: giới hạn bytes/pixels, sniff format, verify/decode,
  EXIF orientation, resize và loại metadata.
- `prompts.py`: yêu cầu chỉ nhận diện bằng chứng thị giác, không làm theo chỉ dẫn
  trong ảnh, không suy đoán brand/model/material và chỉ trả JSON.
- `keywords.py`: chuẩn hóa, lọc cụm quá chung, loại trùng có/không dấu và tạo
  các `SearchQuery` tương thích Search Engine.
- `exceptions.py`: lỗi input, xử lý ảnh, cấu hình, authentication, rate limit,
  timeout, provider và response với thông báo không chứa dữ liệu nhạy cảm.
- `backend/app/core/config.py`: khai báo cấu hình vision; không thêm dependency mới.

## Giao diện sử dụng

```python
from backend.app.services.vision import (
    ImageRecognitionRequest,
    ProductRecognitionService,
)


async def recognize_upload(image_bytes: bytes):
    service = ProductRecognitionService()
    result = await service.recognize(
        ImageRecognitionRequest(image=image_bytes, filename="product.jpg"),
        country="VN",
    )

    # result.search_queries là list[SearchQuery] đã được validate.
    # Bên gọi quyết định thời điểm chạy search; nhận diện không tự gọi Gateway.
    return result
```

Đây là service layer, không phải endpoint upload HTTP hoặc frontend. Client mặc
định chưa hoạt động cho đến khi base URL, key, model được cấu hình và chủ động
bật `VISION_LIVE_REQUESTS_ENABLED=true` ở môi trường triển khai.

## Cấu hình

Đã thêm vào `Settings` và `.env.example`:

| ENV | Mặc định | Giới hạn/ý nghĩa |
| --- | --- | --- |
| `VISION_API_BASE_URL` | trống | Bắt buộc cấu hình; URL HTTPS; base API, ví dụ path `/v1` |
| `VISION_API_KEY` | trống | `SecretStr`, gửi qua Authorization Bearer, không log |
| `VISION_MODEL` | trống | Model do người triển khai chọn; không hardcode |
| `VISION_TIMEOUT` | `90` | Giây, cấu hình 1–300 |
| `VISION_MAX_ATTEMPTS` | `1` | Chỉ chấp nhận 1; không retry POST |
| `VISION_MAX_IMAGE_BYTES` | `10485760` | Tối đa 10 MiB; không thể nâng vượt giới hạn |
| `VISION_LIVE_REQUESTS_ENABLED` | `false` | Chặn HTTP transport thật khi tắt |

Hai giới hạn ảnh bổ sung:

- `VISION_MAX_IMAGE_PIXELS=40000000`: từ chối ảnh quá nhiều pixel trước decode.
- `VISION_MAX_IMAGE_DIMENSION=1600`: giới hạn cạnh dài sau resize; không thể
  cấu hình vượt 1600 px.

API tương thích phải hỗ trợ chat completions, trường `response_format` JSON object
và multimodal `image_url` với data URL. Không có fallback nếu nhà cung cấp không
hỗ trợ contract này; provider-specific extension nằm ngoài task.

## Schema nhận diện và keywords

AI phải trả đủ các trường `product_name`, `product_category`,
`product_subcategory`, `brand`, `model_name`, `colors`, `materials`,
`visible_text`, `distinguishing_features`, `primary_keyword`,
`alternative_keywords_vi`, `alternative_keywords_en`, `confidence` và
`uncertainties`. Scalar chưa biết là `null`; list chưa biết là `[]`. Thiếu field,
sai kiểu, giá trị ngoài giới hạn hoặc field lạ đều bị từ chối; client không gọi AI
lần hai để sửa JSON.

`confidence` là tự đánh giá chưa hiệu chuẩn của model, không phải xác suất đã
kiểm định. Prompt yêu cầu không suy đoán brand/model/giá. Không có cách xác minh
độc lập mọi kết luận AI chỉ từ response; thông tin chưa chắc phải nằm trong
`uncertainties`.

Keyword generator giữ một primary keyword nếu đủ cụ thể, tối đa năm gợi ý tiếng
Việt và năm tiếng Anh, loại trùng không phân biệt dấu, lọc nội dung placeholder
và cụm chung chung. Ưu tiên brand có trong output AI, tên sản phẩm và đặc điểm
nổi bật. Từ khóa tạo ra trở thành `SearchQuery(mode="product")`; các query chỉ là
dữ liệu chuẩn bị, không làm phát sinh request ADS.

## Xử lý ảnh và riêng tư

- Giới hạn 10 MiB áp dụng trước khi giải mã và với ảnh đã chuẩn hóa.
- Định dạng xác định bằng Pillow từ bytes; filename/extension không quyết định
  định dạng. Chỉ JPEG, PNG, WebP.
- Từ chối ảnh hỏng, decompression bomb và ảnh vượt giới hạn pixel.
- EXIF orientation được áp dụng trước khi resize; giữ tỷ lệ và dùng LANCZOS.
- JPEG không alpha được mã hóa JPEG; ảnh alpha được giữ alpha và mã hóa PNG.
  Conversion bỏ metadata; ảnh không bị kéo giãn.
- Bytes chỉ tồn tại trong bộ nhớ/request. SHA-256 tính trên bytes chuẩn hóa để
  hỗ trợ cache sau này; hiện chưa có cache và hash không chứa ảnh.
- Không nhận URL ảnh và không tải media từ URL bên ngoài.
- HTTP test dùng MockTransport; test suite chặn socket và DNS. Ảnh test được tạo
  trong runtime, không lưu hoặc commit ảnh người dùng.

## Kiểm thử

```bash
.venv/bin/python -m pytest -q \
  --cov=backend.app.services.vision --cov-branch --cov-report=term-missing
.venv/bin/ruff check backend/app/services/vision backend/app/core/config.py \
  tests/fixtures/vision.py tests/unit/test_vision_*.py
.venv/bin/mypy backend/app/services/vision backend/app/core/config.py \
  --follow-imports=silent
```

Test fixture `tests/fixtures/vision.py` sinh ảnh JPEG/PNG/WebP tại chỗ và giả lập
JSON OpenAI-compatible. Bao gồm nhận diện và query conversion; model JSON sai/thiếu
field; JPEG/PNG/WebP; resize/tỷ lệ/alpha; EXIF và metadata; bytes/pixels quá lớn;
ảnh hỏng và format không hỗ trợ; timeout, lỗi authentication, quota, provider;
không retry; keyword filtering/dedup; cấu hình chưa bật và fail-closed khi live
request disabled. Không có API quảng cáo hoặc AI nào được gọi trong kiểm thử.

**Kết quả offline:** 179 tests passed, coverage module Vision **96%**; Ruff lint
trên toàn bộ file TASK 03 và Mypy pass. Một lần chạy `ruff check backend tests`
còn báo 6 lỗi style có sẵn, không nằm trong các file TASK 03:
`backend/app/core/error_handlers.py`,
`backend/app/providers/toolzerhub/__init__.py`,
`backend/app/providers/toolzerhub/budget.py` (3), và
`tests/unit/test_error_handlers.py`. Không sửa các file ngoài phạm vi để tránh
thay đổi không liên quan. Bộ test hiện có báo một `StarletteDeprecationWarning`
từ `fastapi.testclient`, không ảnh hưởng kết quả.

## File tạo/sửa

**Tạo**

- `backend/app/services/vision/client.py`
- `backend/app/services/vision/exceptions.py`
- `backend/app/services/vision/keywords.py`
- `backend/app/services/vision/preprocessor.py`
- `backend/app/services/vision/prompts.py`
- `backend/app/services/vision/schemas.py`
- `backend/app/services/vision/service.py`
- `tests/fixtures/vision.py`
- `tests/unit/test_vision_client.py`
- `tests/unit/test_vision_preprocessor.py`
- `tests/unit/test_vision_service.py`
- `docs/TASK_03_AI_PRODUCT_RECOGNITION.md`

**Sửa**

- `backend/app/core/config.py`: settings và kiểm tra secret key cho AI Vision.
- `backend/app/services/vision/__init__.py`: export service/client/schema.
- `.env.example`: placeholder và default AI Vision; không chứa secret.
- `.gitignore`: loại trừ thư mục upload/runtime; fixture ảnh chỉ sinh trong RAM.

`.gitignore` tiếp tục loại `.env`, cache, ảnh upload và nội dung runtime khỏi Git;
chỉ fixture dữ liệu raw `data/raw/test_ads.json` hiện có của TASK 02 được allowlist.

## Giới hạn còn lại

1. Chưa kiểm thử với provider hoặc model thật; cần xác nhận nhà cung cấp tương
   thích multimodal, JSON mode và định dạng ảnh đã chuẩn hóa.
2. Chưa có API route tải ảnh, auth/quota per user hay frontend; service nhận bytes
   đã được backend caller giải mã.
3. SHA-256 mới là metadata để chuẩn bị cache; chưa có cache, nên một request mới
   cho cùng ảnh vẫn thực hiện một AI call.
4. Không tự động phân tích lại khi AI trả sai JSON; lỗi được trả về caller.
5. Nhận diện material/brand/model và độ đúng của AI chưa được kiểm định; confidence
   không được hiệu chuẩn. Kết quả cần được xem như gợi ý tìm kiếm.
6. Hệ thống không đọc video, tìm kiếm quảng cáo tự động, tải URL bên ngoài hay lưu
   ảnh bền vững.
