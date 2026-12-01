from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field, SecretStr

from backend.app.services.media.schemas import MediaSchema, PositiveFloat, Sha256
from backend.app.services.search.schemas import SearchQuery
from backend.app.services.vision.schemas import KeywordSuggestions, ProductRecognition

SourcePlatform = Literal["facebook", "instagram", "tiktok", "direct", "ads_api"]
VideoKind = Literal["reel", "video", "direct_video", "ad_video"]


@dataclass(frozen=True)
class ResolvedVideoURL:
    source_platform: SourcePlatform
    video_kind: VideoKind
    source_video_id: str | None
    normalized_source_url: str
    fetch_url: str = field(repr=False)


@dataclass(frozen=True)
class SourceContract:
    """Trusted backend registration, never a permission supplied by an end user.

    A contract reference is evidence to review, not automatic verification of rights.
    No real source is registered by default. Exact media hosts include redirects.
    """

    source_platform: SourcePlatform
    allowed_media_hosts: frozenset[str]
    contract_reference: str
    permission_reference: str
    credential_host: str | None = None
    headers: tuple[tuple[str, SecretStr], ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class AuthorizedMedia:
    source: ResolvedVideoURL
    contract: SourceContract = field(repr=False)
    url: str = field(repr=False)


class VideoURLRecognitionResult(MediaSchema):
    source_platform: SourcePlatform
    source_video_id: str | None
    normalized_source_url: str = Field(min_length=1, max_length=1024)
    video_sha256: Sha256
    duration_seconds: PositiveFloat
    recognition: ProductRecognition
    keywords: KeywordSuggestions
    search_queries: list[SearchQuery] = Field(max_length=11)
    processing_time_ms: float = Field(ge=0)
