from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.services.search.schemas import SearchQuery

ShortProductText = Annotated[str, Field(min_length=1, max_length=120)]
KeywordText = Annotated[str, Field(min_length=1, max_length=200)]
EvidenceText = Annotated[str, Field(min_length=1, max_length=300)]


class ImageRecognitionRequest(BaseModel):
    """In-memory image upload; never include the bytes in repr, JSON or logs."""

    model_config = ConfigDict(extra="forbid", strict=True)

    image: bytes = Field(repr=False, exclude=True, min_length=1)
    filename: str | None = Field(default=None, max_length=255)

    @field_validator("filename")
    @classmethod
    def basename_only(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "/" in value or "\\" in value or value in {".", ".."}:
            raise ValueError("Filename must not contain a path")
        return value


class ProductRecognition(BaseModel):
    """Strict AI output. Confidence is an uncalibrated model self-assessment."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    product_name: str | None = Field(min_length=1, max_length=200)
    product_category: str | None = Field(min_length=1, max_length=120)
    product_subcategory: str | None = Field(min_length=1, max_length=120)
    brand: str | None = Field(min_length=1, max_length=120)
    model_name: str | None = Field(min_length=1, max_length=120)
    colors: list[ShortProductText] = Field(max_length=20)
    materials: list[ShortProductText] = Field(max_length=20)
    visible_text: list[EvidenceText] = Field(max_length=30)
    distinguishing_features: list[EvidenceText] = Field(max_length=30)
    primary_keyword: KeywordText | None
    alternative_keywords_vi: list[KeywordText] = Field(max_length=20)
    alternative_keywords_en: list[KeywordText] = Field(max_length=20)
    confidence: float | None = Field(
        ge=0, le=1, description="AI self-assessment; not a calibrated probability"
    )
    uncertainties: list[EvidenceText] = Field(max_length=30)


class KeywordSuggestions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    primary_keyword: KeywordText | None
    alternative_keywords_vi: list[KeywordText] = Field(max_length=5)
    alternative_keywords_en: list[KeywordText] = Field(max_length=5)


class ProductRecognitionResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    recognition: ProductRecognition
    keywords: KeywordSuggestions
    image_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    search_queries: list[SearchQuery] = Field(max_length=11)


@dataclass(frozen=True)
class PreparedImage:
    """Normalized image payload; repr intentionally omits image bytes."""

    data: bytes = field(repr=False)
    mime_type: Literal["image/jpeg", "image/png"]
    sha256: str
    width: int
    height: int


@dataclass(frozen=True)
class PreparedVideoFrame:
    """A selected, already normalized image with its video seek target."""

    timestamp_seconds: float
    image: PreparedImage = field(repr=False)
