from typing import Any, Literal

import httpx

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import GatewayRequiredError
from backend.app.providers.toolzerhub.budget import RequestBudget


class ToolzerHubClient:
    """Deprecated compatibility shim; provider traffic uses GatewayClient."""

    ALLOWED_BASE_URL = "https://api.toolzerhub.com"

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        budget: RequestBudget | None = None,
    ):
        self.settings = settings or get_settings()
        self.budget = budget
        self._transport = transport

    async def _request(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise GatewayRequiredError()

    async def search_ads(
        self,
        keyword: str,
        country: str | None = None,
        active_status: Literal[
            "all", "active", "inactive"
        ] = "active",
        media_type: Literal[
            "all", "image", "video", "meme"
        ] = "all",
        exact_match: bool = False,
        page_size: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        raise GatewayRequiredError()

    async def get_ad_details(
        self,
        library_id: str,
        page_id: str,
        country: str | None = None,
    ) -> dict[str, Any]:
        raise GatewayRequiredError()

    async def get_page_ads(
        self,
        page_id: str,
        country: str | None = None,
        active_status: str = "all",
        media_type: str = "all",
        page_size: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        raise GatewayRequiredError()

    async def get_credits(self) -> dict[str, Any]:
        raise GatewayRequiredError()
