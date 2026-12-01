import warnings
from hashlib import sha256
from io import BytesIO
from typing import ClassVar, Literal

from PIL import Image, ImageOps, UnidentifiedImageError

from backend.app.core.config import Settings, get_settings
from backend.app.services.vision.exceptions import (
    VisionImageProcessingError,
    VisionImageTooLargeError,
    VisionUnsupportedImageError,
    VisionValidationError,
)
from backend.app.services.vision.schemas import ImageRecognitionRequest, PreparedImage


class ImagePreprocessor:
    SUPPORTED_FORMATS: ClassVar[frozenset[str]] = frozenset({"JPEG", "PNG", "WEBP"})

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def prepare(self, upload: ImageRecognitionRequest | bytes) -> PreparedImage:
        image_bytes = (
            upload.image if isinstance(upload, ImageRecognitionRequest) else upload
        )
        if not isinstance(image_bytes, bytes) or not image_bytes:
            raise VisionValidationError()
        if len(image_bytes) > self.settings.vision_max_image_bytes:
            raise VisionImageTooLargeError()

        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(image_bytes)) as source:
                    self._validate_header(source)
                    source.verify()
                with Image.open(BytesIO(image_bytes)) as source:
                    self._validate_header(source)
                    source.load()
                    oriented = ImageOps.exif_transpose(source)
                    oriented.thumbnail(
                        (
                            self.settings.vision_max_image_dimension,
                            self.settings.vision_max_image_dimension,
                        ),
                        Image.Resampling.LANCZOS,
                    )
                    return self._encode(oriented)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise VisionImageTooLargeError() from None
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
            raise VisionImageProcessingError() from None

    def _validate_header(self, image: Image.Image) -> None:
        if image.format not in self.SUPPORTED_FORMATS:
            raise VisionUnsupportedImageError()
        width, height = image.size
        if width < 1 or height < 1:
            raise VisionImageProcessingError()
        if width * height > self.settings.vision_max_image_pixels:
            raise VisionImageTooLargeError()

    def _encode(self, image: Image.Image) -> PreparedImage:
        has_alpha = "A" in image.getbands() or "transparency" in image.info
        normalized = image.convert("RGBA" if has_alpha else "RGB")
        normalized.info.clear()
        output = BytesIO()
        mime_type: Literal["image/png", "image/jpeg"]
        if has_alpha:
            normalized.save(output, format="PNG", optimize=True)
            mime_type = "image/png"
        else:
            normalized.save(output, format="JPEG", quality=88, optimize=True)
            mime_type = "image/jpeg"

        payload = output.getvalue()
        if len(payload) > self.settings.vision_max_image_bytes:
            raise VisionImageTooLargeError()
        return PreparedImage(
            data=payload,
            mime_type=mime_type,
            sha256=sha256(payload).hexdigest(),
            width=normalized.width,
            height=normalized.height,
        )
