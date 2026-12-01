from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

CacheState = Literal["hit", "miss", "stale", "bypass"]
Cursor = Annotated[
    str, StringConstraints(strip_whitespace=False, min_length=1, max_length=32768)
]
AdIdentifier = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,64}$")]


class GatewayRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    provider: str = Field(
        default="toolzerhub",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$",
    )
    country: str = Field(
        default="VN",
        pattern=r"^(?:[A-Z]{2}|ALL)$",
    )

    @field_validator("country", mode="before")
    @classmethod
    def normalize_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value


class SearchRequest(GatewayRequest):
    keyword: str = Field(min_length=1, max_length=250)
    active_status: Literal["all", "active", "inactive"] = "active"
    media_type: Literal["all", "image", "video", "meme"] = "all"
    exact_match: bool = False
    page_size: int = Field(default=10, ge=1, le=100)
    cursor: Cursor | None = None


class DetailsRequest(GatewayRequest):
    library_id: AdIdentifier
    page_id: AdIdentifier


class PageRequest(GatewayRequest):
    page_id: AdIdentifier
    active_status: Literal["all", "active", "inactive"] = "all"
    media_type: Literal["all", "image", "video", "meme"] = "all"
    page_size: int = Field(default=10, ge=1, le=100)
    cursor: Cursor | None = None


class GatewayResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    success: Literal[True]
    data: Any
    request_id: str | None = None
    provider: str | None = None
    cache: CacheState | None = None


class ProviderInfo(BaseModel):
    model_config = ConfigDict(extra="allow")

    slug: str
    name: str
    kind: str
    capabilities: list[str] = Field(default_factory=list)
    mapping_configured: bool = False


class AdMedia(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    type: Literal["image", "video"]
    url: str
    thumbnail_url: str | None = None


class MetricRange(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    lower: int | None = None
    upper: int | None = None


class NormalizedAd(BaseModel):
    """ADS API v1 normalized contract; never normalize raw provider snapshots here."""

    model_config = ConfigDict(extra="allow", strict=True)

    provider: str
    library_id: str
    page_id: str | None = None
    page_name: str | None = None
    page_url: str | None = None
    title: str | None = None
    body: str | None = None
    description: str | None = None
    cta_text: str | None = None
    landing_url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_active: bool | None = None
    platforms: list[str] = Field(default_factory=list)
    media: list[AdMedia] = Field(default_factory=list)
    impressions: MetricRange | None = None


class GatewayPageMetadata(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    schema_version: Literal["1.0"] = "1.0"
    provider: str
    count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    duplicate_count: int = Field(default=0, ge=0)
    next_cursor: Cursor | None = None
    has_more: bool | None = None

    @model_validator(mode="after")
    def consistent_cursor(self) -> "GatewayPageMetadata":
        if self.has_more is True and self.next_cursor is None:
            raise ValueError("Gateway has_more requires a continuation cursor")
        return self


class GatewayAdsPage(GatewayPageMetadata):
    items: list[NormalizedAd]
