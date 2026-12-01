from backend.app.services.media.sources.base import VideoSourceAdapter
from backend.app.services.media.sources.exceptions import VideoSourceContractError
from backend.app.services.media.sources.schemas import (
    AuthorizedMedia,
    ResolvedVideoURL,
    SourceContract,
)
from backend.app.services.media.sources.security import validate_contract, validate_url


class DirectVideoAdapter(VideoSourceAdapter):
    """Generic HTTPS GET contract only; no host/permission is enabled by default."""

    def __init__(
        self, contract: SourceContract | None = None, *, ads_media: bool = False
    ):
        self.source_platform = "ads_api" if ads_media else "direct"
        self.contract = contract
        if contract is not None:
            validate_contract(contract)
            if contract.source_platform != self.source_platform:
                raise VideoSourceContractError()

    async def resolve(self, source: ResolvedVideoURL) -> AuthorizedMedia:
        if self.contract is None or source.source_platform != self.source_platform:
            raise VideoSourceContractError()
        validate_url(source.fetch_url, self.contract.allowed_media_hosts)
        return AuthorizedMedia(
            source=source, contract=self.contract, url=source.fetch_url
        )
