# TASK 04.1 — Video Processing & Frame Extraction

Ngày kiểm chứng: **2026-12-02**. Trạng thái: **DONE (offline)**.
TASK 04 tổng thể vẫn **IN PROGRESS**. Chỉ xử lý file local; chưa thực hiện
TASK 04.2 hoặc 04.3.

Commit triển khai và kiểm thử: **`a30dcb7`**. Báo cáo và cập nhật Master Plan
được commit riêng sau khi đã có kết quả nghiệm thu.

## Kết quả và phạm vi

Đã bổ sung service bất đồng bộ `VideoProcessingService.process(local_path)`:

1. Nhận đường dẫn file thường local; từ chối URL, symlink, FIFO, device, file
   rỗng, file thiếu và file vượt dung lượng trước khi chạy FFprobe.
2. Copy theo chunk 1 MiB vào thư mục tạm riêng, đồng thời tính SHA-256; không
   đọc toàn bộ video vào RAM. Kiểm tra giới hạn cả trước và trong lúc copy.
3. Kiểm tra container từ nội dung MP4/MOV hoặc EBML DocType `webm`, rồi xác nhận
   bằng FFprobe. Extension không quyết định định dạng; playlist và Matroska
   thông thường không nằm trong danh sách hỗ trợ.
4. Đọc duration, kích thước hiển thị, FPS, codec, orientation và display rotation.
   Từ chối metadata không hợp lệ, file không có video stream hữu dụng, attached
   picture và lỗi giải mã khi trích frame. Không yêu cầu audio stream.
5. Chọn tối đa 12 timestamp phân bố từ đầu đến gần cuối video; clip rất ngắn
   giảm số ứng viên theo duration × FPS. Chỉ chạy một FFmpeg tại một thời điểm
   trong mỗi job, tối đa một ảnh cho mỗi lần gọi.
6. Áp dụng rotation của video, resize cạnh dài tối đa 1280, giữ tỷ lệ với sai số
   làm tròn không quá một pixel; không upscale, không crop.
7. Tái sử dụng `ImagePreprocessor` của Vision Engine để verify, chuẩn hóa ảnh,
   loại metadata, kiểm tra giới hạn và tạo `PreparedImage` cùng SHA-256. Không
   viết lại pipeline xử lý ảnh của TASK 03.
8. Chấm điểm bằng Pillow, loại frame đen/quá mờ và loại gần trùng bằng dHash
   64 bit. Chọn tối đa bốn frame, sau đó trả theo thứ tự timestamp.
9. Xóa toàn bộ file làm việc khi thành công, lỗi, timeout hoặc hủy request.
   File gốc thuộc caller và không bị sửa/xóa.

Không thêm Python dependency. Không dùng model AI local, PyTorch hoặc TensorFlow.
Không có AI request, ToolzerHub/RapidAPI request, social downloader, cache, database,
upload route, frontend hoặc deployment trong task này.

## Tổ chức module

| File trong `backend/app/services/media/` | Vai trò |
| --- | --- |
| `video.py` | Điều phối, shared concurrency gate, deadline, copy/hash và cleanup |
| `probe.py` | Sniff container và đọc/validate FFprobe JSON |
| `extractor.py` | Phân bố timestamp và trích frame bằng FFmpeg |
| `selector.py` | Đánh giá chất lượng và chọn frame |
| `fingerprint.py` | dHash 64 bit và Hamming distance |
| `schemas.py` | Metadata, quality, frame và processing result |
| `exceptions.py` | Lỗi media có mã/status, thông báo đã sanitize |
| `_runtime.py` | Subprocess async, giới hạn output, kill/reap và join worker |
| `__init__.py` | Export giao diện service/schema |

## Cách dùng nội bộ

```python
from pathlib import Path

from backend.app.services.media import VideoProcessingService


async def prepare_local_video(path: Path):
    result = await VideoProcessingService().process(path)
    for frame in result.selected_frames:
        prepared_image = frame.image  # PreparedImage của Vision Engine hiện có
        # TASK 04.2 sẽ quyết định sử dụng ảnh này; không gọi AI tại đây.
        assert prepared_image.sha256 == frame.sha256
    return result
```

Result gồm `video_sha256`, `duration_seconds`, `width`, `height`, `fps`, `codec`,
`candidate_frame_count`, `selected_frame_count`, `processing_time_ms`,
`selected_frames`, cùng `orientation` và `rotation_degrees`.

Mỗi frame có `timestamp_seconds`, `width`, `height`, `sha256`,
`perceptual_hash`, `quality` và thuộc tính nội bộ `image: PreparedImage`.
`image` bị loại khỏi repr, JSON và `model_dump`; không đưa bytes/base64 vào log.
Các bytes được giữ trong result trong RAM tới khi caller giải phóng result.
Service không ghi log nội dung video, frame, đường dẫn nguồn hoặc stderr FFmpeg.

Kích thước trong result là kích thước video **sau khi tính display rotation**,
trước resize; kích thước từng frame là kích thước thực sau resize. Timestamp là
vị trí seek yêu cầu; video VFR có thể trả frame gần nhất sau vị trí đó, không phải
timestamp PTS chính xác từng frame. `processing_time_ms` gồm thời gian chờ slot,
copy, probe, extraction và selection, đo tới lúc tạo result trước cleanup cuối.

## Cấu hình và giới hạn tài nguyên

Đã khai báo trong `Settings` và `.env.example`:

| ENV | Mặc định | Validation |
| --- | --- | --- |
| `VIDEO_MAX_BYTES` | `104857600` | 1–104857600 bytes; có thể hạ, không nâng quá 100 MiB |
| `VIDEO_MAX_DURATION` | `180` | Số hữu hạn, lớn hơn 0 và không quá 180 giây |
| `VIDEO_CANDIDATE_FRAMES` | `12` | 1–12 |
| `VIDEO_SELECTED_FRAMES` | `4` | 1–4, không vượt số candidate |
| `VIDEO_FRAME_MAX_DIMENSION` | `1280` | 16–1280 px; đồng thời tuân thủ giới hạn Vision |
| `VIDEO_PROCESS_TIMEOUT` | `60` | Số hữu hạn, lớn hơn 0 và không quá 300 giây |
| `VIDEO_MAX_CONCURRENT_JOBS` | `1` | 1–4 job trên cùng event loop |
| `VIDEO_FFMPEG_THREADS` | `2` | 1–8, áp dụng cho decoder/encoder |
| `FFMPEG_PATH` | `ffmpeg` | Chuỗi executable/path không rỗng, tối đa 4096 ký tự, không NUL/CR/LF |
| `FFPROBE_PATH` | `ffprobe` | Như `FFMPEG_PATH`; executable thiếu trả dependency error khi chạy |

Bốn cấu hình video placeholder cũ chưa có consumer (`MAX_VIDEO_SIZE_MB`,
`MAX_VIDEO_DURATION`, `VIDEO_MAX_KEYFRAMES`, `FFMPEG_THREADS`) được thay bằng tên
chuẩn ở trên; không có hai bộ giới hạn video độc lập. Khi cấu hình môi trường,
cần chuyển sang các tên mới.

Các giới hạn bổ sung:

- Gate dùng chung giữa các instance trên cùng event loop. Hai instance đặt
  concurrency khác nhau bị từ chối; không âm thầm tạo hai gate độc lập. Nhiều
  process/worker hoặc nhiều event loop có gate riêng, vì vậy tổng concurrency
  triển khai sẽ nhân theo số worker; hiện chưa có distributed job queue.
- Deadline chung bao gồm thời gian chờ gate, copy/hash, probe, trích frame và
  chuẩn hóa. Khi timeout/hủy, kill process group bằng SIGKILL, drain pipe và
  `wait()` để reap subprocess trực tiếp. Cleanup/join có thể kéo dài thêm một
  khoảng ngắn sau deadline; Python worker thread đang chạy không bị cưỡng chế
  kill mà được join trước khi xóa thư mục.
- Copy/hash, đọc frame và Pillow chạy qua `asyncio.to_thread`; subprocess dùng
  `asyncio.create_subprocess_exec`, không `shell=True`. Không tạo process song
  song bên trong job. Filter graph giới hạn một thread; decoder và encoder mỗi
  bên có giới hạn riêng, nên giá trị 2 không phải hard cap tổng số OS thread.
- FFmpeg/FFprobe chỉ cho protocol `file` và demuxer `mov,matroska,webm`.
  MOV external references và absolute aliases bị tắt rõ ràng. Không cho HTTP,
  HTTPS, TCP, concat hoặc HLS làm đầu vào.
- FFprobe stdout tối đa 128 KiB; stderr tối đa 64 KiB. FFmpeg stdout tối đa
  1 KiB; stderr tối đa 64 KiB. Tràn pipe output làm job lỗi và dừng subprocess;
  cleanup drain phần còn lại mà không tích lũy vào RAM.
- Probesize 1 MiB, analyzeduration 5 giây dữ liệu; `max_alloc` 64 MiB cho từng
  allocation FFmpeg, không phải hard cap tổng RSS.
- Input tối đa 40 triệu pixel, đồng thời tuân thủ `VISION_MAX_IMAGE_PIXELS`;
  mỗi chiều tối đa 16384, FPS lớn hơn 0 và tối đa 240. Hiện chỉ nhận square-pixel
  video và rotation là bội số 90 độ; anamorphic/arbitrary rotation bị từ chối.
- Disk tạm: một bản copy input không quá 100 MiB và một JPEG đang trích; JPEG
  có `-fs` tối đa min(8 MiB, giới hạn bytes ảnh Vision), kiểm tra lại kích thước
  trước khi đọc và xóa ngay sau khi đọc. `-fs` có thể vượt nhẹ theo packet ghi
  cuối; output vượt ngưỡng bị từ chối. Số ảnh/độ phân giải/codec đầu ra đều cố định.
- RAM không chứa toàn bộ video. Tối đa 12 ảnh chuẩn hóa, mỗi ảnh chịu giới hạn
  bytes của Vision (mặc định 10 MiB), cùng buffers giải mã có giới hạn kích thước.
  Result giữ tối đa bốn ảnh. Không tuyên bố đây là hard cap tổng RSS của process;
  chưa benchmark tải production hoặc áp cgroup memory limit.

## Chất lượng và phát hiện trùng

Đánh giá trên ảnh grayscale thu nhỏ tối đa 256 px, không thay đổi frame trả ra:

- `brightness`: độ sáng trung bình chuẩn hóa 0–1.
- `dark_fraction`: tỷ lệ pixel có giá trị dưới 24/255.
- `clipped_fraction`: tỷ lệ pixel có giá trị từ 245/255.
- `sharpness`: variance của Laplacian rời rạc, loại viền ảnh khi tính.
- `detail_coverage`: tỷ lệ trong 16 ô có độ lệch chuẩn sáng ít nhất 8/255.
- `score`: kết hợp độ nét 55%, exposure 25%, detail coverage 20%, phạt vùng cháy
  sáng; giới hạn kết quả 0–1.

Loại frame nếu dark fraction > 0.9, brightness < 0.06, sharpness < 12 hoặc detail
coverage < 0.125. Xếp theo score giảm dần, chọn frame không có dHash cách frame
đã chọn quá gần (Hamming distance ≤ 6), rồi sắp theo thời gian. Nếu không còn
frame đạt tiêu chuẩn, trả `selected_frames=()` và count 0; không đưa frame đen
vào result để đủ quota.

Đây là heuristic thị giác, **không phải** khả năng xác minh sản phẩm bị che
khuất. Detail coverage chỉ là tín hiệu vùng ít chi tiết; nhiễu, chữ overlay hoặc
nền phức tạp vẫn có thể đạt điểm cao. dHash không phân biệt màu tốt và có thể
gộp các cảnh gần giống. Sampling có thể bỏ lỡ sản phẩm xuất hiện rất ngắn; chưa
phát hiện scene, chưa OCR, chưa có AI selection hoặc multi-frame recognition.

## Dependency trên VPS và kiểm thử offline

Ban đầu VPS thiếu cả `ffmpeg` và `ffprobe`. Đã cài package hệ thống bằng:

```bash
apt-get update -qq
apt-get install -y -qq ffmpeg
ffmpeg -version
ffprobe -version
```

Đã chạy thực tế trên Linux/Python 3.12.3 với **FFmpeg và FFprobe
6.1.1-3ubuntu5**. Không cần dependency Python mới. Fixture trong
`tests/fixtures/video.py` chỉ sinh video tổng hợp bằng FFmpeg trong thư mục tạm;
không commit video hay frame nhị phân.

Test fixture kiểm tra đủ hai binary. Nếu thiếu, các test cần binary được báo
**SKIPPED với lý do rõ ràng**; skip không được tính là integration thành công.
Lần nghiệm thu trên VPS này có **0 skipped**.

Lệnh đã chạy:

```bash
.venv/bin/python -m pytest -q \
  --cov=backend.app.services.media --cov-branch --cov-report=term-missing --tb=short
.venv/bin/ruff check backend/app/services/media backend/app/core/config.py \
  tests/fixtures/video.py tests/unit/test_media_*.py --output-format concise
.venv/bin/mypy backend/app/services/media backend/app/core/config.py \
  tests/fixtures/video.py tests/unit/test_media_*.py --follow-imports=silent
```

Kết quả: **277 tests passed**, trong đó **98 tests mới** cho TASK 04.1;
coverage module media gồm branch **94%**; **Ruff pass**, **Mypy pass trên 17
source files**. Full pytest chạy 24.76 giây trong lần nghiệm thu. Có một
`StarletteDeprecationWarning` hiện hữu từ `fastapi.testclient`; không có lỗi test
hay cảnh báo Pillow mới. Các lỗi Ruff cũ ngoài phạm vi TASK 03/04.1 không được sửa.

Các tình huống đã kiểm chứng:

- MP4 ngang có audio; MOV dọc không audio; WebM không audio; extension giả.
- Metadata, FPS phân số và display rotation thực; clip một frame không oversample.
- Landscape/portrait 1600×900 và 900×1600 resize đúng 1280×720, 720×1280;
  video nhỏ giữ nguyên kích thước, không crop/upscale.
- Video hỏng, metadata sai, audio-only không có video stream, định dạng/playlist
  không hỗ trợ, input rỗng/URL/thiếu/symlink/FIFO/directory.
- Video tổng hợp 181 giây bị từ chối trước extraction; file tổng hợp mở rộng
  sparse tới 100 MiB + 1 bị từ chối trước probe mà không đọc vào RAM.
- Frame tĩnh lặp chỉ giữ một; video đen trả zero selected; ảnh quá mờ/quá sáng và
  ảnh rất nhỏ được xử lý; chất lượng/xếp hạng/dedupe/cap bốn ảnh.
- Timeout và cancellation ở cả probe lẫn extraction, với FFmpeg thật đang chạy;
  subprocess không còn tồn tại và thư mục tạm rỗng sau job.
- Cancellation ngay lúc spawn process; kill process group gồm descendant;
  stdout/stderr tràn không làm kẹt cleanup; lỗi không lộ stderr.
- Concurrency chia sẻ giữa instance, timeout trong hàng chờ không chiếm slot,
  event loop vẫn chạy trong lúc worker làm I/O; worker được join trước cleanup.
- Thiếu executable báo dependency error; frame output thiếu/rỗng/quá lớn bị
  từ chối; lỗi Vision preprocessor vẫn dọn đủ file tạm.
- Frame dùng đúng `PreparedImage`, SHA-256 khớp bytes, chuyển được sang
  `ImageRecognitionRequest` và `ImagePreprocessor`; JSON/repr không chứa payload.
  Không gọi Vision client để kiểm tra tương thích.

Test suite hiện có tiếp tục chặn socket/DNS và live ADS requests. FFmpeg chạy
ở process riêng nên được chặn network bằng protocol/demuxer allowlist trong
chính command; không dựa vào monkeypatch socket của Python để bảo vệ FFmpeg.

## Giới hạn còn lại và bước tiếp theo

1. Đây là service layer cho backend caller tin cậy cung cấp file local, chưa có
   HTTP upload, auth, quota theo user, queue/distributed limiter hoặc isolation
   container cho decoder. Chỉ sử dụng binary hệ thống được cập nhật bảo mật.
2. Không có benchmark production; 60 giây là deadline, không bảo đảm mọi file
   hợp lệ đều xử lý kịp. Video codec nặng hoặc GOP dài có thể timeout.
3. Chỉ verify container/metadata và các vùng được decode khi sampling; không quét
   toàn bộ video để chứng minh mọi packet trong vùng không sampled đều nguyên vẹn.
4. Chưa dùng tập quảng cáo thực để hiệu chỉnh threshold chất lượng/dHash. Các
   giới hạn FPS/pixel/SAR/rotation và timestamp seek được nêu rõ ở trên.
5. TASK 04.2 mới kết nối frame với nhận diện sản phẩm; TASK 04.3/adapter URL chưa
   thực hiện. Không tải Facebook/TikTok, không dùng credit và không deploy.

## Kiểm tra trước khi commit

Chỉ đưa source, test, `.env.example`, báo cáo này và `MASTER_PLAN.md` vào Git.
Kiểm tra `git diff --check`, tên file staged và quét secret trên nội dung staged
trước mỗi commit/push. Không stage `.env`, credential, binary video/frame,
upload, cache hoặc kết quả test runtime.

Trước commit triển khai đã quét **18 file text staged, 0 findings** bằng scanner
pattern cho private key, token API phổ biến, JWT, credential trong URL và literal
credential; không in giá trị có thể là secret. Đây là kiểm tra pattern trên thay
đổi của task, không phải chứng nhận audit toàn bộ repository/history.
