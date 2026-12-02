from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

Cursor = Annotated[
    str, StringConstraints(strip_whitespace=False, min_length=1, max_length=32768)
]
SearchMode = Literal["keyword", "product", "exact"]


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

    @model_validator(mode="after")
    def apply_exact_mode(self) -> "SearchQuery":
        if self.mode == "exact":
            self.exact_match = True
        return self
