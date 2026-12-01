from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.services.matching.text import normalize_label, normalize_model

Origin = Literal["keyword", "image_recognition", "video_recognition", "ad_text", "provided"]
MatchClass = Literal[
    "SAME_PRODUCT_CANDIDATE", "SIMILAR_PRODUCT", "RELATED_PRODUCT",
    "INSUFFICIENT_DATA", "UNRELATED_PRODUCT",
]
SignalName = Literal[
    "text", "brand", "model", "category", "colors", "materials", "features", "visual",
]
Score = Annotated[float, Field(ge=0, le=100)]
Label = Annotated[str, Field(min_length=1, max_length=250)]
Attribute = Annotated[str, Field(min_length=1, max_length=120)]
Feature = Annotated[str, Field(min_length=1, max_length=300)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
DHash = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]


class MatchingSchema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class VisualFingerprint(MatchingSchema):
    """Existing normalized image/frame hashes; whole-video hashes are not accepted."""

    kind: Literal["image", "video_frame"] = "image"
    sha256: Sha256 | None = None
    perceptual_hash: DHash | None = None
    algorithm: Literal["vision-image-sha256+dhash64-v1"] = "vision-image-sha256+dhash64-v1"

    @model_validator(mode="after")
    def require_hash(self) -> "VisualFingerprint":
        if self.sha256 is None and self.perceptual_hash is None:
            raise ValueError("An existing image or frame fingerprint is required")
        return self


class ProductProfile(MatchingSchema):
    """Canonical comparison values; caller retains original display data/provenance."""

    origin: Origin = "provided"
    evidence_reference: str | None = Field(default=None, min_length=1, max_length=300)
    name: Label | None = None
    brand: Attribute | None = None
    model: Attribute | None = None
    category: Attribute | None = None
    subcategory: Attribute | None = None
    colors: tuple[Attribute, ...] = Field(default=(), max_length=20)
    materials: tuple[Attribute, ...] = Field(default=(), max_length=20)
    features: tuple[Feature, ...] = Field(default=(), max_length=30)
    texts: tuple[Annotated[str, Field(max_length=4000)], ...] = Field(
        default=(), max_length=3, repr=False
    )
    visuals: tuple[VisualFingerprint, ...] = Field(default=(), max_length=4)
    recognition_confidence: float | None = Field(default=None, ge=0, le=1)
    uncertainties: tuple[Feature, ...] = Field(default=(), max_length=30)

    @field_validator("name", "brand", "category", "subcategory")
    @classmethod
    def canonical_labels(cls, value: str | None) -> str | None:
        return normalize_label(value)

    @field_validator("model")
    @classmethod
    def canonical_model(cls, value: str | None) -> str | None:
        return normalize_model(value)

    @field_validator("colors", "materials", "features", "texts")
    @classmethod
    def canonical_lists(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            normalized for value in values
            if (normalized := normalize_label(value)) is not None
        ))


class MatchCandidate(MatchingSchema):
    provider: str = Field(min_length=1, max_length=100)
    library_id: str = Field(min_length=1, max_length=128)
    profile: ProductProfile


class MatchSignal(MatchingSchema):
    field: SignalName
    score: Score | None
    weight: int = Field(ge=0, le=100)
    contribution: Score | None


class Contradiction(MatchingSchema):
    field: SignalName
    code: str
    penalty: Score
    score_cap: Score


class VisualComparison(MatchingSchema):
    score: Score | None = None
    method: Literal["sha256", "dhash64", "unavailable"] = "unavailable"
    hamming_distance: int | None = Field(default=None, ge=0, le=64)
    query_index: int | None = Field(default=None, ge=0, le=3)
    candidate_index: int | None = Field(default=None, ge=0, le=3)


class ProductMatch(MatchingSchema):
    provider: str
    library_id: str
    classification: MatchClass
    matching_score: Score | None
    text_score: Score | None
    visual_score: Score | None
    formula_version: str
    query_origin: Origin
    candidate_origin: Origin
    signals: tuple[MatchSignal, ...]
    visual: VisualComparison
    evidence_weight: int = Field(ge=0, le=100)
    base_score: Score | None
    penalty: Score
    score_cap: Score | None
    contradictions: tuple[Contradiction, ...]
    reason_codes: tuple[str, ...]


class MatchingResults(MatchingSchema):
    items: tuple[ProductMatch, ...]
    input_count: int = Field(ge=0, le=1000)
    duplicate_count: int = Field(ge=0, le=1000)
    formula_version: str
    scope: Literal["provided_candidates"] = "provided_candidates"
