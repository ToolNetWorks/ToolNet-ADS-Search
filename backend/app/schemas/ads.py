from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.app.schemas.ad_transparency import AdTransparency
from backend.app.utils.metric_ranges import parse_count_range

# Official Meta publisher platforms (lowercase) - matches ADS API contract
VALID_PUBLISHER_PLATFORMS = frozenset(
    {
        "facebook",
        "instagram",
        "whatsapp",
        "messenger",
        "threads",
        "audience_network",
    }
)

# Official Meta messaging destinations (lowercase) - matches ADS API contract
VALID_MESSAGING_DESTINATIONS = frozenset(
    {
        "whatsapp",
        "messenger",
        "instagram_direct",
    }
)

META_PUBLISHER_PLATFORMS: tuple[str, ...] = tuple(sorted(VALID_PUBLISHER_PLATFORMS))
MetaPublisherPlatform = Literal[
    "facebook",
    "instagram",
    "whatsapp",
    "messenger",
    "threads",
    "audience_network",
]
MESSAGE_DESTINATION_APPS: tuple[str, ...] = (
    *sorted(VALID_MESSAGING_DESTINATIONS),
    "other",
)
MessagingDestination = Literal["whatsapp", "messenger", "instagram_direct"]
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


class NormalizedAd(AdTransparency):
    """Provider-neutral ad record used across search and analytics domains.

    Matches ADS API NormalizedAd contract with:
    - publisher_platforms: ad distribution platforms (where ad runs)
    - messaging_destinations: click-to-message destinations (where messages go)
    """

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
    # Legacy single-value field (deprecated, kept for backward compatibility)
    message_destination_app: MessageDestinationApp | None = None
    # New multi-value field matching ADS API contract
    messaging_destinations: list[MessagingDestination] = Field(default_factory=list)
    landing_url: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_active: bool | None = None
    # Renamed from 'platforms' to match ADS API contract
    publisher_platforms: list[str] = Field(
        default_factory=list,
        validation_alias=AliasChoices("publisher_platforms", "platforms"),
    )
    media: list[AdMedia] = Field(default_factory=list)
    impressions: MetricRange | None = None

    @model_validator(mode="before")
    @classmethod
    def map_impressions_display_field(cls, value: Any) -> Any:
        """Map ADS API ``impressions_with_index`` into the canonical range."""

        if not isinstance(value, dict):
            return value
        if value.get("impressions") is not None:
            return value
        parsed = parse_count_range(value.get("impressions_with_index"))
        if parsed is None:
            return value
        lower, upper = parsed
        if lower is None and upper is None:
            return value
        payload = dict(value)
        payload["impressions"] = {"lower": lower, "upper": upper}
        return payload

    @model_validator(mode="before")
    @classmethod
    def prefer_canonical_platform_field(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if "publisher_platforms" not in value or "platforms" not in value:
            return value
        payload = dict(value)
        payload.pop("platforms", None)
        return payload

    @field_validator("publisher_platforms", mode="before")
    @classmethod
    def normalize_publisher_platforms(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        platforms = {
            item.strip().casefold()
            for item in value
            if isinstance(item, str) and item.strip()
        }
        unsupported = platforms - VALID_PUBLISHER_PLATFORMS
        if unsupported:
            raise ValueError("Unsupported publisher platform value.")
        return sorted(platforms)

    @property
    def platforms(self) -> list[str]:
        """Deprecated: use publisher_platforms instead. Kept for backward compatibility."""
        return self.publisher_platforms
