from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from backend.app.schemas.ads import VALID_PUBLISHER_PLATFORMS

Cursor = Annotated[
    str, StringConstraints(strip_whitespace=False, min_length=1, max_length=32768)
]
SearchMode = Literal["keyword", "product", "exact"]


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


class SearchQuery(BaseModel):
    """Shared, provider-neutral submitted keyword search contract."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: str = Field(
        default="toolzerhub",
        pattern=r"^[a-z0-9][a-z0-9_-]{0,99}$",
    )
    country: str = Field(default="VN", pattern=r"^(?:[A-Z]{2}|ALL)$")
    keyword: str = Field(min_length=1, max_length=250)
    active_status: Literal["all", "active", "inactive"] = "active"
    media_type: Literal["all", "image", "video"] = "all"
    exact_match: bool = False
    page_size: int = Field(default=10, ge=1, le=100)
    cursor: Cursor | None = None
    mode: SearchMode = "keyword"
    # New: publisher_platforms as list[str] (backward compatible with comma-separated string)
    publisher_platforms: str | list[str] | None = Field(default=None, max_length=120)

    @field_validator("country", mode="before")
    @classmethod
    def normalize_country(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("keyword")
    @classmethod
    def searchable_text(cls, value: str) -> str:
        if not any(character.isalnum() for character in value):
            raise ValueError("Search query must contain letters or numbers")
        return value

    @field_validator("publisher_platforms", mode="before")
    @classmethod
    def normalize_publisher_platforms(cls, value):
        return _normalize_publisher_platforms(value)

    @model_validator(mode="after")
    def apply_exact_mode(self) -> "SearchQuery":
        if self.mode == "exact":
            self.exact_match = True
        return self
