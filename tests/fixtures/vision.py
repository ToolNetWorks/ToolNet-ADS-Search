import json
from io import BytesIO

from PIL import Image, ImageDraw


def make_image(
    image_format: str = "JPEG",
    *,
    size: tuple[int, int] = (96, 64),
    exif_orientation: int | None = None,
    metadata: bool = False,
) -> bytes:
    image = Image.new("RGBA" if image_format == "PNG" else "RGB", size, "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        (size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4),
        fill="royalblue",
    )
    options = {}
    if exif_orientation is not None:
        exif = Image.Exif()
        exif[274] = exif_orientation
        options["exif"] = exif
    if metadata:
        options["comment"] = json.dumps({"private": "fixture-only"}).encode()
    buffer = BytesIO()
    image.save(buffer, format=image_format, **options)
    return buffer.getvalue()


def recognition_payload(**changes):
    payload = {
        "product_name": "Dép sandal nam quai ngang",
        "product_category": "Dép nam",
        "product_subcategory": "Dép sandal quai ngang",
        "brand": None,
        "model_name": None,
        "colors": ["xanh navy", "trắng"],
        "materials": ["không xác định từ ảnh"],
        "visible_text": [],
        "distinguishing_features": ["quai ngang", "đế dày"],
        "primary_keyword": "dép sandal nam quai ngang",
        "alternative_keywords_vi": [
            "dép sandal nam quai ngang",
            "dép nam đế dày",
            "dép dép",
        ],
        "alternative_keywords_en": [
            "men's slide sandals",
            "men slide sandals",
            "men's slide sandals",
        ],
        "confidence": 0.82,
        "uncertainties": ["Chất liệu không nhìn thấy rõ"],
    }
    payload.update(changes)
    return payload


def openai_response(content: str | dict | None = None):
    if isinstance(content, dict):
        content = json.dumps(content, ensure_ascii=False)
    if content is None:
        content = json.dumps(recognition_payload(), ensure_ascii=False)
    return {
        "id": "offline-vision-response",
        "choices": [{"message": {"role": "assistant", "content": content}}],
    }
