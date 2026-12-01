# TASK 05 — Product Matching Engine

Ngày nghiệm thu: **2026-12-02**. Phạm vi: service matching **offline**, trên tập
quảng cáo caller đã lấy được. TASK 04 giữ **IN PROGRESS** vì blocker contract
nguồn video; thay đổi này không sửa TASK 04.3 hoặc ToolNet ADS API.
Trạng thái: **DONE OFFLINE**. Commit triển khai: **`8c956d6`**.
Tiến độ roadmap sau nghiệm thu: **4/19**; TASK 06 vẫn TODO.

## Module và ba đường vào độc lập

`backend/app/services/matching/` gồm:

| File | Vai trò |
|---|---|
| `schemas.py` | Profile chuẩn hóa, fingerprint, candidate, signal, contradiction và kết quả có giải thích. |
| `normalization.py` | Keyword/SearchQuery, ProductRecognitionResult ảnh, VideoProductRecognitionResult video và NormalizedAd/SearchAd. |
| `text.py` | Tái sử dụng normalization tiếng Việt của Search Engine, token Dice và so sánh tập thuộc tính. |
| `visual.py` | SHA-256 ảnh/frame và dHash 64 bit; dùng nguyên Hamming distance/threshold của Media Engine. |
| `scoring.py` | Công thức/trọng số/version, contradiction, classification và breakdown. |
| `service.py` | Chấm điểm, ranking và dedup trên candidate đã có; không có HTTP client. |
| `exceptions.py`, `__init__.py` | Lỗi input giới hạn và public interface. |

Ba entry point của `ProductProfileNormalizer`:

- `from_keyword(str | SearchQuery)`: tên sản phẩm/từ khóa, chỉ tạo bằng chứng
  văn bản. Không đoán brand/model từ chuỗi query hoặc gọi AI.
- `from_image(ProductRecognitionResult, perceptual_hash=...)`: lấy thuộc tính
  từ kết quả TASK 03 đã có; dùng `image_sha256` của ảnh đã được Vision chuẩn
  hóa. dHash chỉ có khi caller cung cấp fingerprint đã có.
- `from_video(VideoProductRecognitionResult, perceptual_hashes=...)`: lấy thuộc
  tính joint recognition TASK 04.2 và SHA-256 các frame đã phân tích. Không dùng
  SHA-256 cả video để so với ảnh. Mapping dHash phải thuộc SHA-256 những frame
  đó; sai association bị từ chối. Không trích frame hay gọi nhận diện lần nữa.

Ví dụ với dữ liệu đã có trong backend:

```python
from backend.app.services.matching import ProductMatchingService, ProductProfileNormalizer

normalizer = ProductProfileNormalizer()
query = normalizer.from_keyword("Bình giữ nhiệt")
# Hoặc dùng riêng một trong hai đầu vào sau:
# query = normalizer.from_image(existing_image_result)
# query = normalizer.from_video(existing_video_result)
result = ProductMatchingService().match_ads(query, existing_search_response.data.items)
```

Matching không tự submit SearchQuery, tìm alternative keyword, gọi search,
chuyển trang, lấy detail hoặc tải media. `SearchAd` là subtype của `NormalizedAd`
được nhận trực tiếp; response/cursor/filter/provenance của Search Engine vẫn do
caller giữ. `scope="provided_candidates"` không đại diện toàn bộ kho quảng cáo.

## Profile và nguồn bằng chứng

Profile gồm name, brand, model, category/subcategory, colors, materials,
distinguishing features, tối đa ba field text, tối đa bốn fingerprint, origin,
evidence reference và confidence/uncertainties từ recognition nếu có.

- Name/brand/category và tập thuộc tính dùng `search.relevance.normalize_text`:
  casefold, Unicode NFKD, bỏ dấu, `đ` → `d`, ranh giới token và khoảng trắng.
  Không stemming, dịch ngôn ngữ hoặc suy luận synonym/taxonomy.
- Model dùng Unicode NFKC/casefold/khoảng trắng, giữ dấu phân cách và chữ số:
  `T-500` khác `T500` hoặc `T-501`. Không fuzzy-match identifier.
- Null, chuỗi không có token và marker unknown/không xác định/không rõ được
  chuyển thành thiếu dữ liệu. Các tập được dedup; không đưa unknown material
  vào matching như thể là chất liệu thật. Recognition không có tên sản phẩm
  chính hữu dụng không được dùng overlay/keyword/brand để dựng sản phẩm khác.
- Profile giữ giá trị canonical để so sánh; caller giữ dữ liệu gốc để hiển thị.
  Confidence AI được giữ làm metadata, không nhân điểm hoặc xem là xác suất.
  Uncertainties được ghi nhận bằng reason code, không âm thầm xóa bất định.

Gateway contract hiện tại không có product attributes hoặc hash đã xác minh.
`from_ad()` chỉ đọc title/body/description thành **các field riêng**; không biến
title thành tên sản phẩm đã xác minh, không lấy tên Fanpage làm brand, không đọc
extra field không có contract và không lấy URL media làm fingerprint.

Caller có thể truyền `evidence={(provider, library_id): ProductProfile(...)}`
vào `match_ads()` khi đã có thuộc tính/hash từ record đáng tin cậy hoặc nhận
diện trước đó, kèm origin/evidence_reference tương ứng. Đây là dữ liệu đầu vào,
không phải enrichment tự chạy. Key không thuộc tập quảng cáo bị từ chối; không
ghép dữ liệu giữa provider. Output có provider/Library ID và origin hai phía;
reference/giá trị nguồn được caller giữ trong profile để đối chiếu.

## Công thức `product-match-v1.0`

Mỗi signal có `score` trong 0–100 hoặc **null**, weight và contribution riêng:

| Signal | Weight | Cách tính |
|---|---:|---|
| text | 30 | Max token Dice giữa từng field name/text hai phía; không nối field để tạo khớp giả. |
| brand | 15 | Hai giá trị canonical có thật: bằng nhau 100, khác nhau 0. |
| model | 20 | So identifier chính xác: bằng nhau 100, khác nhau 0. |
| category | 10 | Token Dice của parent category; nếu parent khớp 100 và cả hai có subcategory thì dùng Dice của subcategory. Không thay parent thiếu bằng subcategory. |
| colors | 5 | Dice giữa các tập nhãn màu canonical. |
| materials | 5 | Dice giữa các tập nhãn chất liệu canonical. |
| features | 5 | Dice giữa các tập đặc điểm canonical; không chấm thêm lần nữa theo từng từ. |
| visual | 10 | Best pair ảnh/frame: SHA bằng nhau → 100; nếu không thì dHash gần nhất với threshold hiện có. |

Với tập token/nhãn A và B, `Dice = 200 × |A ∩ B| / (|A| + |B|)`.
Một phía không có dữ liệu thì signal và contribution là **null**, không phải
điểm 0 giả. `evidence_weight` là tổng weight các signal thực sự so sánh được.

```text
contribution_i = weight_i × score_i / 100       (chỉ cho signal có dữ liệu)
base_score     = sum(contribution_i)
penalty        = sum(penalty của contradiction)
matching_score = min(max(0, base_score - penalty), score_cap hoặc 100)
```

Không có signal nào so sánh được: `base_score=matching_score=null`. Trọng số
luôn tổng 100, không chia lại theo số field đã có: khớp keyword đơn thuần có
thể đạt tối đa 30, không được nâng thành 100 vì thiếu toàn bộ thuộc tính khác.
Đây là điểm bằng chứng đã quan sát với coverage riêng, **không phải xác suất**
cùng sản phẩm; dữ liệu phong phú có thể đạt điểm cao hơn dữ liệu thưa. Các
contribution và tổng được làm tròn bốn chữ số thập phân, có thể tái tính từ output.

Visual dùng SHA-256 của **ảnh/frame chuẩn hóa cùng contract**; SHA bằng nhau
chỉ xác nhận cùng asset. SHA khác nhau mà thiếu dHash không chứng minh ảnh khác
sản phẩm: `visual_score=null`. dHash có khoảng cách d ≤ 6 thì
`visual_score=100 × (1-d/64)`, d > 6 thì 0. Best pair có chỉ số hai phía, method
và distance; SHA trùng ưu tiên hơn dHash. Hash algorithm/độ dài được validate.
Không có hash tương thích thì visual null; không tải ảnh để bổ sung dữ liệu.

## Contradiction và classification

Chỉ hai phía đều có field và score field bằng 0 mới tạo contradiction. Features
không giao nhau không tự bị coi là mâu thuẫn định danh. Penalty/cap:

| Field | Penalty | Cap |
|---|---:|---:|
| brand | 25 | 39 |
| model | 20 | 59 |
| category, gồm subcategory khi parent khớp | 25 | 29 |
| colors | 5 | 79 |
| materials | 10 | 69 |

Nhiều contradiction cộng penalty và lấy cap nhỏ nhất. Màu/chất liệu khác có thể
là biến thể; chúng chặn nhãn same nhưng không tự chứng minh khác product family.
Category là so sánh từ vựng trên nhãn đã cung cấp: hai nhãn dịch khác ngôn ngữ
hoặc taxonomy khác có thể bị coi là xung đột. Chưa có semantic/taxonomy mapper.

Classification chạy theo thứ tự:

1. Không có score hoặc không có text so sánh được → `INSUFFICIENT_DATA`, kể cả
   chỉ có ảnh trùng hoặc brand trùng. Thuộc tính nguồn thiếu không được dựng thêm.
2. Category contradiction → `UNRELATED_PRODUCT` theo policy lexical v1.
3. Không có contradiction, score ≥ 65, text ≥ 80 và **cả brand lẫn model khớp
   chính xác** → `SAME_PRODUCT_CANDIDATE`. Đây là ứng viên cần kiểm chứng, không
   xác nhận cùng SKU. Sản phẩm không có định danh brand/model giữ ở similar/related.
4. Không mâu thuẫn brand, score ≥ 40, text ≥ 60 và ít nhất một trong brand,
   category, features đạt ≥ 50 → `SIMILAR_PRODUCT`. Model khác có thể là biến thể.
5. Text ≥ 35 hoặc brand/model/category đạt 100 → `RELATED_PRODUCT`.
6. Các trường hợp còn lại có text đã so sánh → `UNRELATED_PRODUCT`.

Mọi kết quả có signal breakdown, độ đầy đủ, base/penalty/cap, contradiction
codes, formula version và reason codes. Trùng từ khóa hoặc ảnh gần giống riêng
lẻ không đủ điều kiện same. Không có thuộc tính/ảnh thì không tạo thuộc tính
hoặc visual score giả để làm kết quả có vẻ đầy đủ.

## Ranking, dedup và giới hạn tài nguyên

Ranking: same candidate → similar → related → insufficient → unrelated; trong
mỗi nhóm theo score giảm dần, evidence_weight giảm dần, provider và Library ID
tăng dần. Null score đứng sau score có dữ liệu trong cùng nhóm. Tie ổn định
theo ID, không phụ thuộc thứ tự input của các record khác nhau.

Dedup chỉ theo **(provider, Library ID)**, giữ record đầu tiên, không trộn
evidence mâu thuẫn hoặc chọn duplicate có điểm cao nhất. Hai quảng cáo khác ID
cùng sản phẩm/ảnh vẫn là hai record; không triển khai creative clustering TASK 07
hoặc suy ra cùng campaign. Duplicate count chỉ tính trong batch caller cung cấp.

Batch tối đa 1000 candidate; name 250 ký tự, brand/model/category 120, colors
và materials mỗi tập tối đa 20, features 30 × 300 ký tự, visual tối đa 4 × 4
cặp mỗi candidate. Ba field text mỗi field tối đa 4000 ký tự; chỉ `from_ad()`
cắt field ad về giới hạn này trước canonicalization, vì Gateway text không có
cap. Profile do caller gửi vượt cap bị từ chối. Không IO, không bytes media,
không model/vector index, không DB, dependency mới, job nền hoặc cache.

## Kiểm thử và giới hạn nghiệm thu

Test mới dùng fixture metadata tổng hợp và schema engine hiện có. Spy cấm mọi
Gateway search/detail/page, SearchService, Vision client, image/video recognition
và video processing trong integration matching; fixture toàn suite chặn socket/DNS.
Đã kiểm tra ba entry point độc lập, tiếng Việt, identifier, unknown/null, cùng
keyword nhưng khác sản phẩm, brand/model/category contradiction, variant,
SHA/dHash, visual-only, điểm/cap/coverage, ranking/tie, dedup và bảo toàn cursor.

```bash
.venv/bin/python -m pytest -q tests/unit/test_matching_*.py \
  tests/unit/test_search_*.py tests/unit/test_vision_*.py \
  tests/unit/test_media_recognition.py --cov=backend.app.services.matching \
  --cov-branch --cov-report=term-missing --tb=short
.venv/bin/ruff check backend/app/services/matching tests/fixtures/matching.py \
  tests/unit/test_matching_*.py
.venv/bin/mypy backend/app/services/matching tests/fixtures/matching.py \
  tests/unit/test_matching_*.py --follow-imports=silent
.venv/bin/python -m pytest -q --cov=backend.app.services.matching \
  --cov=backend.app.services.media --cov=backend.app.services.vision \
  --cov-branch --cov-report=term-missing --tb=short
```

Kết quả thực tế:

- **77 test mới**; test mới + regression Search/Vision/video recognition:
  **302 passed** (16.18 giây).
- Full pytest cuối chạy **một lần: 601 passed, 0 skipped** (46.82 giây), từ
  baseline 524. Một StarletteDeprecationWarning hiện hữu; không sửa ngoài task.
- Matching coverage gồm branch **99%** (263 statements, 0 statement missed;
  một nhánh tie của visual chưa được exercise), Media/Vision giữ **96%**;
  tổng Matching/Media/Vision **96%**. Scoring, schema, normalization, service
  matching và text đều **100%** theo báo cáo coverage.
- Scoped Ruff pass, Mypy pass **12 file Python**, `git diff --check` pass.
- Secret scan **12 file source/test staged + 2 tài liệu: 0 findings**; quét lại
  toàn bộ 14 file đã commit trước push. Chỉ stage source/test/tài liệu trong
  allowlist; không có .env, credential, video/ảnh nhị phân hoặc artifact runtime.
  Đây là scan pattern trên thay đổi của task, không phải audit toàn bộ lịch sử.
- Không có AI/Gateway/video network request, credit, dependency mới, database,
  deployment hoặc thay đổi source của Search/Vision/Media/TASK 04.3.

Các trọng số/threshold là heuristic v1 được kiểm chứng chức năng bằng fixture,
chưa được hiệu chuẩn bằng tập nhãn sản phẩm thực. dHash chỉ so bố cục/độ sáng,
không nhận diện ngữ nghĩa, có thể trùng ở ảnh nền/ảnh đơn sắc; sparse video
frames có thể bỏ lỡ sản phẩm. Không tuyên bố matching production hoặc semantic
multilingual đã được xác minh. HTTP route/UI, auth/quota, database/index và
collector không nằm trong TASK 05; không triển khai TASK 06 hoặc live/deploy.
