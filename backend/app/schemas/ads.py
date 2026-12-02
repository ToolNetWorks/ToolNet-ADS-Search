from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

META_PUBLISHER_PLATFORMS: tuple[str, ...] = (
    "facebook",
    "instagram",
    "whatsapp",
    "messenger",
    "threads",
    "audience_network",
)
MetaPublisherPlatform = Literal[
    "facebook",
    "instagram",
    "whatsapp",
    "messenger",
    "threads",
    "audience_network",
]
MESSAGE_DESTINATION_APPS: tuple[str, ...] = (
    "whatsapp",
    "messenger",
    "instagram_direct",
    "other",
)
MessageDestinationApp = Literal[
    "whatsapp",
    "messenger",
    "instagram_direct",
    "other",
]


class AdMedia(BaseModel):
    """Normalized creative-media metadata shared by ADS domains."""

    model_config = ConfigDict(extra="allow", strict=True)

    type: Literal["image", "video"]
    url: str
    thumbnail_url: str | None = None


class MetricRange(BaseModel):
    """A source-provided lower/upper range; missing bounds remain unknown."""

    model_config = ConfigDict(extra="allow", strict=True)

    lower: int | None = None
    upper: int | None = None


class NormalizedAd(BaseModel):
    """Provider-neutral ad record used across search and analytics domains."""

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
    message_destination_app: MessageDestinationApp | None = None
    landing_url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_active: bool | None = None
    platforms: list[str] = Field(default_factory=list)
    media: list[AdMedia] = Field(default_factory=list)
    impressions: MetricRange | None = None
