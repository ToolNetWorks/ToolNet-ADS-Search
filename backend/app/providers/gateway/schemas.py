from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from backend.app.schemas.ads import (
    VALID_PUBLISHER_PLATFORMS,
    AdMedia,
    MetricRange,
    NormalizedAd,
)
from backend.app.schemas.search import Cursor

__all__ = [
    "AdIdentifier",
    "AdMedia",
    "CacheState",
    "Cursor",
    "DetailsRequest",
    "GatewayAdsPage",
    "GatewayPageMetadata",
    "GatewayRequest",
    "GatewayResponse",
    "MetricRange",
    "NormalizedAd",
    "PageRequest",
    "ProviderInfo",
    "SearchRequest",
]

CacheState = Literal["hit", "miss", "stale", "bypass"]
AdIdentifier = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,64}$")]


def _normalize_publisher_platforms(value: str | list[str] | None) -> list[str] | None:
    """Normalize publisher_platforms: lowercase, deduplicate, validate against known platforms."""
    if value is None:
        return None
    if isinstance(value, str):
        parts = [p.strip().lower() for p in value.split(",") if p.strip()]
    elif isinstance(value, list):
        parts = [str(p).strip().lower() for p in value if str(p).strip()]
    else:
        return None
    # Deduplicate while preserving order
    seen = set()
    result = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            result.append(p)
    if not result:
        return None
    # Validate against known platforms
    invalid = [p for p in result if p not in VALID_PUBLISHER_PLATFORMS]
    if invalid:
        raise ValueError(
            f"Invalid publisher_platforms: {invalid}. Valid: {sorted(VALID_PUBLISHER_PLATFORMS)}"
        )
    return result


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
    # New: publisher_platforms as list[str] (backward compatible with comma-separated string)
    publisher_platforms: str | list[str] | None = Field(default=None, max_length=120)

    @field_validator("publisher_platforms", mode="before")
    @classmethod
    def normalize_publisher_platforms(cls, value):
        return _normalize_publisher_platforms(value)

    def get_publisher_platforms_param(self) -> str | None:
        """Get publisher_platforms as comma-separated string for upstream APIs."""
        platforms = self.publisher_platforms
        if platforms:
            return ",".join(platforms)
        return None


class DetailsRequest(GatewayRequest):
    library_id: AdIdentifier
    page_id: AdIdentifier


class PageRequest(GatewayRequest):
    page_id: AdIdentifier
    active_status: Literal["all", "active", "inactive"] = "all"
    media_type: Literal["all", "image", "video", "meme"] = "all"
    page_size: int = Field(default=10, ge=1, le=100)
    cursor: Cursor | None = None
    # New: publisher_platforms as list[str] (backward compatible with comma-separated string)
    publisher_platforms: str | list[str] | None = Field(default=None, max_length=120)

    @field_validator("publisher_platforms", mode="before")
    @classmethod
    def normalize_publisher_platforms(cls, value):
        return _normalize_publisher_platforms(value)

    def get_publisher_platforms_param(self) -> str | None:
        """Get publisher_platforms as comma-separated string for upstream APIs."""
        platforms = self.publisher_platforms
        if platforms:
            return ",".join(platforms)
        return None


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


class GatewayPageMetadata(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    schema_version: Literal["1.0", "unified-response-v2"] = "1.0"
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
