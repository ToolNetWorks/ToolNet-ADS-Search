"""Wire contracts verified against source backend /openapi.json specifications."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

InstagramProviderMode = Literal["graph", "session", "auto"]


class FacebookIdentityRequest(BaseModel):
    """OpenAPI schema IdentityInput for POST /v1/facebook/uid."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)


class FacebookIdentityResponse(BaseModel):
    """OpenAPI schema IdentityOutput returned by /v1/facebook/uid."""

    model_config = ConfigDict(extra="allow")

    source: str
    uid: str
    kind: str
    method: str
    resolved_url: str


class FacebookReelsRequest(BaseModel):
    """OpenAPI schema ReelsInput for POST/GET /v1/facebook/reels."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    limit: int = Field(default=1000, ge=1, le=20000)
    cursor: str | None = Field(default=None, min_length=1, max_length=2048)


class FacebookScanDetails(BaseModel):
    """OpenAPI schema ScanDetails nested in ReelsOutput."""

    model_config = ConfigDict(extra="allow")

    scrolls: int
    elapsed_ms: int
    stop_reason: str
    complete: bool | None = None


class FacebookReelsResponse(BaseModel):
    """OpenAPI schema ReelsOutput returned by /v1/facebook/reels.

    Note: collects public page reel permalink URLs (`reels: list[str]`), not
    single-video downloadable CDN MP4 URLs.
    """

    model_config = ConfigDict(extra="allow")

    source: str
    uid: str | None = None
    uid_method: str | None = None
    total: int
    reels: list[str]
    scan: FacebookScanDetails
    warnings: list[str]
    next_cursor: str | None = None
    has_more: bool | None = None
    upstream_status: int | None = None
    retry_after: str | None = None


class FacebookPageDetailsResponse(BaseModel):
    """OpenAPI schema PageDetails returned by GET /page/details."""

    model_config = ConfigDict(extra="allow")

    uid: str
    reels_page_id: str | None = None
    name: str | None = None
    username: str | None = None
    profile_url: str
    profile_picture: str | None = None
    followers: int | None = None
    description: str | None = None
    category: str | None = None
    resolved: bool
    status: str


class FacebookReelItem(BaseModel):
    """OpenAPI schema ReelItem nested in PageReels."""

    model_config = ConfigDict(extra="allow")

    id: str
    url: str
    caption: str | None = None
    owner_uid: str
    created_at: str | None = None
    thumbnail: str | None = None


class FacebookPagination(BaseModel):
    """OpenAPI schema Pagination nested in PageReels."""

    model_config = ConfigDict(extra="allow")

    has_more: bool
    next_cursor: str | None = None
    complete: bool
    stop_reason: str
    error_code: str | None = None
    error_message: str | None = None


class FacebookPageReelsResponse(BaseModel):
    """OpenAPI schema PageReels returned by GET /page/reels."""

    model_config = ConfigDict(extra="allow")

    reels_page_id: str
    total: int
    items: list[FacebookReelItem]
    pagination: FacebookPagination
    upstream_status: int | None = None
    retry_after: str | None = None
    warnings: list[str] = Field(default_factory=list)


class InstagramInput(BaseModel):
    """OpenAPI schema Input for POST /v1/instagram/uid."""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(default=None, max_length=2048)
    url: str | None = Field(default=None, max_length=2048)
    provider: InstagramProviderMode | None = None


class InstagramReelsInput(BaseModel):
    """OpenAPI schema ReelsInput for POST /v1/instagram/reels."""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(default=None, max_length=2048)
    url: str | None = Field(default=None, max_length=2048)
    provider: InstagramProviderMode | None = None
    limit: int = Field(default=10, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=2048)
