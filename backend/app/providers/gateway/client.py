import hashlib
import hmac
from contextlib import nullcontext
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from backend.app.core.config import Settings, get_settings
from backend.app.core.exceptions import LiveRequestsDisabledError, ValidationError
from backend.app.providers.gateway.exceptions import (
    GatewayAuthenticationError,
    GatewayBusyError,
    GatewayConflictError,
    GatewayHTTPError,
    GatewayPermissionError,
    GatewayProviderUnavailableError,
    GatewayQuotaExceededError,
    GatewayResponseError,
    GatewayTimeoutError,
    GatewayUnavailableError,
)
from backend.app.providers.gateway.schemas import (
    DetailsRequest,
    GatewayResponse,
    PageRequest,
    ProviderInfo,
    SearchRequest,
)
from backend.app.providers.usage import record_provider_request


class GatewayClient:
    """HTTP client for ToolNet ADS API; never retries requests."""

    API_PREFIX = "/api/v1"

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        *, client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._transport = transport
        self._client = client

    def _base_url(self) -> str:
        if not self.settings.ads_api_base_url.strip():
            raise GatewayUnavailableError()

        parts = urlsplit(self.settings.ads_api_base_url.strip())
        if (
            parts.scheme != "https"
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise GatewayUnavailableError()

        if not isinstance(self._transport, httpx.MockTransport) and (
            parts.netloc != "toolnet-ads-api.onrender.com" or parts.path.rstrip("/") not in {"", self.API_PREFIX}
        ):
            raise GatewayUnavailableError()
        path = parts.path.rstrip("/")
        if path.endswith(self.API_PREFIX):
            root = parts.geturl().rstrip("/")
        else:
            root = f"{parts.scheme}://{parts.netloc}{path}{self.API_PREFIX}"

        return root

    def _api_key(self) -> str:
        api_key = self.settings.ads_api_internal_key
        if api_key is None or not self.settings.has_ads_api_internal_key:
            raise GatewayUnavailableError()

        value = api_key.get_secret_value().strip()
        expected = self.settings.ads_api_expected_key_sha256
        if expected and not hmac.compare_digest(hashlib.sha256(value.encode()).hexdigest(), expected):
            raise GatewayAuthenticationError()
        return value

    @staticmethod
    def _error_code(response: httpx.Response) -> str | None:
        try:
            payload = response.json()
        except ValueError:
            return None

        if not isinstance(payload, dict):
            return None

        error = payload.get("error")
        if not isinstance(error, dict):
            return None

        code = error.get("code")
        return code if isinstance(code, str) else None

    @classmethod
    def _check_response_status(cls, response: httpx.Response) -> None:
        status_code = response.status_code
        if 200 <= status_code < 300:
            return
        if status_code == 401:
            raise GatewayAuthenticationError()
        if status_code == 403:
            raise GatewayPermissionError()
        if status_code == 409:
            if cls._error_code(response) == "CACHE_BUSY":
                raise GatewayBusyError()
            raise GatewayConflictError()
        if status_code in (408, 504):
            raise GatewayTimeoutError()
        code = cls._error_code(response)
        if status_code == 429 or code == "QUOTA_EXCEEDED":
            raise GatewayQuotaExceededError()
        if code == "PROVIDER_UNAVAILABLE":
            raise GatewayProviderUnavailableError()
        if status_code >= 500:
            raise GatewayUnavailableError()
        raise GatewayHTTPError(status_code)

    async def _request(
        self,
        method: Literal["GET", "POST"],
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api_key = self._api_key()
        if (
            not self.settings.ads_live_requests_enabled
            and not (method == "POST" and path in {"/ads/search", "/ads/details", "/ads/page"}
                     and payload is not None and payload.get("cache_only") is True)
            and not isinstance(self._transport, httpx.MockTransport)
        ):
            raise LiveRequestsDisabledError()
        url = f"{self._base_url()}{path}"

        try:
            context = nullcontext(self._client) if self._client is not None else httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=self._transport,
            )
            async with context as client:
                record_provider_request("gateway", path, cache_only=bool(payload and payload.get("cache_only")))
                response = await client.request(
                    method, url, json=payload,
                    headers={"Accept": "application/json", "X-Internal-API-Key": api_key},
                    timeout=httpx.Timeout(self.settings.ads_api_timeout),
                    follow_redirects=False,
                )
        except httpx.TimeoutException:
            raise GatewayTimeoutError() from None
        except httpx.RequestError:
            raise GatewayUnavailableError() from None

        self._check_response_status(response)

        try:
            result = GatewayResponse.model_validate_json(response.content)
        except (ValueError, PydanticValidationError):
            raise GatewayResponseError() from None

        return result.model_dump(exclude_unset=True)

    async def list_providers(self) -> dict[str, Any]:
        response = await self._request("GET", "/providers")
        providers = response.get("data")
        if not isinstance(providers, list):
            raise GatewayResponseError()
        try:
            response["data"] = [
                ProviderInfo.model_validate(item).model_dump(
                    exclude_unset=True
                )
                for item in providers
            ]
        except (TypeError, PydanticValidationError):
            raise GatewayResponseError() from None
        return response

    async def search_ads(
        self,
        keyword: str,
        country: str | None = None,
        active_status: Literal["all", "active", "inactive"] = "active",
        media_type: Literal["all", "image", "video", "meme"] = "all",
        exact_match: bool = False,
        page_size: int = 10,
        cursor: str | None = None,
        provider: str = "toolzerhub",
        publisher_platforms: list[str] | str | None = None,
        cache_only: bool = False,
    ) -> dict[str, Any]:
        request = self._validate_request(
            SearchRequest,
            keyword=keyword,
            country=country,
            active_status=active_status,
            media_type=media_type,
            exact_match=exact_match,
            page_size=page_size,
            cursor=cursor,
            provider=provider,
            publisher_platforms=publisher_platforms,
        )
        if cache_only:
            request["cache_only"] = True
        return await self._request("POST", "/ads/search", request)

    async def get_ad_details(
        self,
        library_id: str,
        page_id: str,
        country: str | None = None,
        provider: str = "toolzerhub",
        cache_only: bool = False,
    ) -> dict[str, Any]:
        request = self._validate_request(
            DetailsRequest,
            library_id=library_id,
            page_id=page_id,
            country=country,
            provider=provider,
        )
        if cache_only:
            request["cache_only"] = True
        return await self._request("POST", "/ads/details", request)

    async def get_page_ads(
        self,
        page_id: str,
        country: str | None = None,
        active_status: Literal["all", "active", "inactive"] = "all",
        media_type: Literal["all", "image", "video", "meme"] = "all",
        page_size: int = 10,
        cursor: str | None = None,
        provider: str = "toolzerhub",
        publisher_platforms: list[str] | str | None = None,
        cache_only: bool = False,
    ) -> dict[str, Any]:
        request = self._validate_request(
            PageRequest,
            page_id=page_id,
            country=country,
            active_status=active_status,
            media_type=media_type,
            page_size=page_size,
            cursor=cursor,
            provider=provider,
            publisher_platforms=publisher_platforms,
        )
        if cache_only:
            request["cache_only"] = True
        return await self._request("POST", "/ads/page", request)

    @staticmethod
    def _validate_request(
        model: type[BaseModel], **values: Any
    ) -> dict[str, Any]:
        try:
            fields = {
                key: value
                for key, value in values.items()
                if value is not None
            }
            return model.model_validate(fields).model_dump(
                exclude_none=True
            )
        except PydanticValidationError:
            raise ValidationError() from None
