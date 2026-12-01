import asyncio
import weakref
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urljoin

import httpx

from backend.app.core.config import Settings
from backend.app.services.media._runtime import finish, run_sync
from backend.app.services.media.exceptions import VideoUnsupportedFormatError
from backend.app.services.media.probe import sniff_container
from backend.app.services.media.sources.exceptions import (
    VideoDownloadError,
    VideoDownloadFormatError,
    VideoDownloadRedirectError,
    VideoDownloadTimeoutError,
    VideoDownloadTooLargeError,
    VideoSourceSecurityError,
    VideoURLDisabledError,
)
from backend.app.services.media.sources.registry import source_enabled
from backend.app.services.media.sources.schemas import AuthorizedMedia
from backend.app.services.media.sources.security import (
    PinnedHTTPTransport,
    VideoSourceSecurity,
    validate_contract,
    validate_url,
)

_gates: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]
] = weakref.WeakKeyDictionary()
_CONTENT_TYPES = {"video/mp4": "mov", "video/quicktime": "mov", "video/webm": "webm"}
_REDIRECTS = {301, 302, 303, 307, 308}


def _gate(limit: int) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    current = _gates.get(loop)
    if current is not None:
        if current[0] != limit:
            raise VideoSourceSecurityError()
        return current[1]
    semaphore = asyncio.Semaphore(limit)
    _gates[loop] = (limit, semaphore)
    return semaphore


async def _close_download(
    response: httpx.Response | None, transport: httpx.AsyncBaseTransport
) -> None:
    try:
        if response is not None:
            await response.aclose()
    finally:
        await transport.aclose()


class VideoDownloadService:
    def __init__(
        self,
        settings: Settings,
        *,
        security: VideoSourceSecurity | None = None,
        transport: httpx.MockTransport | None = None,
    ) -> None:
        if transport is not None and not isinstance(transport, httpx.MockTransport):
            raise VideoSourceSecurityError()
        self.settings = settings
        self.security = security or VideoSourceSecurity()
        self.transport = transport

    @asynccontextmanager
    async def download(self, media: AuthorizedMedia) -> AsyncIterator[Path]:
        if not source_enabled(self.settings, media.source.source_platform):
            raise VideoURLDisabledError()
        validate_contract(media.contract)
        if media.source.source_platform != media.contract.source_platform:
            raise VideoSourceSecurityError()
        deadline = (
            asyncio.get_running_loop().time() + self.settings.video_download_timeout
        )
        gate = _gate(self.settings.video_download_max_concurrent_jobs)
        acquired = False
        try:
            async with asyncio.timeout_at(deadline):
                await gate.acquire()
                acquired = True
            # The private file and gate outlive the recognition caller's use of the file.
            with TemporaryDirectory(prefix="toolnet-video-url-") as directory:
                target = Path(directory) / "video.media"
                async with asyncio.timeout_at(deadline):
                    await self._download(media, target)
                yield target
        except (TimeoutError, httpx.TimeoutException):
            raise VideoDownloadTimeoutError() from None
        except (httpx.RequestError, OSError):
            raise VideoDownloadError() from None
        finally:
            if acquired:
                gate.release()

    async def _download(self, media: AuthorizedMedia, target: Path) -> None:
        url, original_host = validate_url(media.url, media.contract.allowed_media_hosts)
        credentials = (
            {name: value.get_secret_value() for name, value in media.contract.headers}
            if original_host == media.contract.credential_host
            else {}
        )
        for hop in range(self.settings.video_download_max_redirects + 1):
            url, host = validate_url(url, media.contract.allowed_media_hosts)
            if host != original_host:
                credentials = {}
            destination = await self.security.pin(
                url, media.contract.allowed_media_hosts
            )
            transport = self.transport or PinnedHTTPTransport(destination)
            response: httpx.Response | None = None
            try:
                request = httpx.Request(
                    "GET",
                    url,
                    headers={
                        "Accept": "video/mp4,video/quicktime,video/webm",
                        "Accept-Encoding": "identity",
                        **credentials,
                    },
                    extensions={
                        "timeout": {
                            key: min(10.0, self.settings.video_download_timeout)
                            for key in ("connect", "read", "write", "pool")
                        }
                    },
                )
                response = await transport.handle_async_request(request)
                if response.status_code in _REDIRECTS:
                    location = response.headers.get("location")
                    if (
                        not location
                        or hop >= self.settings.video_download_max_redirects
                        or "\\" in location
                        or any(ord(char) <= 32 or ord(char) == 127 for char in location)
                    ):
                        raise VideoDownloadRedirectError()
                    # Validation + fresh DNS + pinned connection is repeated at the next hop.
                    try:
                        url = urljoin(url, location)
                    except ValueError:
                        raise VideoDownloadRedirectError() from None
                    continue
                if response.status_code != 200:
                    raise VideoDownloadError()
                await self._save(response, target)
                return
            finally:
                cleanup = asyncio.create_task(_close_download(response, transport))
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    # Finish closing without losing cancellation or following another hop.
                    with suppress(Exception):
                        await finish(cleanup)
                    raise
        raise VideoDownloadRedirectError()

    async def _save(self, response: httpx.Response, target: Path) -> None:
        content_type = (
            response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        )
        if (
            content_type not in _CONTENT_TYPES
            or response.headers.get("content-encoding", "identity").lower()
            != "identity"
        ):
            raise VideoDownloadFormatError()
        lengths = response.headers.get_list("content-length")
        declared: int | None = None
        if lengths:
            if (
                len(lengths) != 1
                or not lengths[0].isascii()
                or not lengths[0].isdigit()
                or len(lengths[0]) > 20
            ):
                raise VideoDownloadError()
            declared = int(lengths[0])
            if declared > self.settings.video_max_bytes:
                raise VideoDownloadTooLargeError()
            if declared == 0:
                raise VideoDownloadFormatError()
        total = 0
        prefix = bytearray()
        verified = False
        if not isinstance(response.stream, httpx.AsyncByteStream):
            raise VideoDownloadError()
        with target.open("xb") as writer:
            # Own the close in _download: aiter_raw() closes on EOF before our
            # cancellation-safe cleanup can join it. The pinned HTTP/1.1 transport
            # reads at most 64 KiB; also bound writes for injected mock streams.
            async for chunk in response.stream:
                total += len(chunk)
                if total > self.settings.video_max_bytes:
                    raise VideoDownloadTooLargeError()
                if declared is not None and total > declared:
                    raise VideoDownloadError()
                if not verified:
                    prefix.extend(chunk[: 4096 - len(prefix)])
                    if len(prefix) == 4096:
                        self._check_container(bytes(prefix), content_type)
                        verified = True
                for offset in range(0, len(chunk), 65536):
                    await run_sync(partial(writer.write, chunk[offset : offset + 65536]))
        if not total or declared is not None and total != declared:
            raise VideoDownloadError()
        if not verified:
            self._check_container(bytes(prefix), content_type)

    @staticmethod
    def _check_container(prefix: bytes, content_type: str) -> None:
        try:
            container = sniff_container(prefix)
        except VideoUnsupportedFormatError:
            raise VideoDownloadFormatError() from None
        if container != _CONTENT_TYPES[content_type]:
            raise VideoDownloadFormatError()
