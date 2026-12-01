from backend.app.services.media.sources.exceptions import VideoSourceContractError
from backend.app.services.media.sources.schemas import (
    AuthorizedMedia,
    ResolvedVideoURL,
    SourceContract,
    SourcePlatform,
)


class VideoSourceAdapter:
    """Resolve a known source into authorized media; never scrape or bypass access."""

    source_platform: SourcePlatform
    contract: SourceContract | None = None

    async def resolve(self, source: ResolvedVideoURL) -> AuthorizedMedia:
        raise VideoSourceContractError()
