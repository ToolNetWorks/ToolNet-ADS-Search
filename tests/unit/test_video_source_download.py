import asyncio
from dataclasses import replace

import httpx
import pytest
from pydantic import SecretStr

from backend.app.services.media.sources import downloader
from backend.app.services.media.sources.downloader import VideoDownloadService
from backend.app.services.media.sources.exceptions import (
    VideoDownloadError,
    VideoDownloadFormatError,
    VideoDownloadRedirectError,
    VideoDownloadTimeoutError,
    VideoDownloadTooLargeError,
    VideoSourceError,
    VideoSourceSecurityError,
    VideoURLDisabledError,
)
from backend.app.services.media.sources.security import VideoSourceSecurity
from tests.fixtures.video_sources import (
    MP4_HEADER,
    PUBLIC_IP,
    ChunkStream,
    authorized_media,
    fixture_contract,
    public_security,
    source_settings,
    video_response,
)


@pytest.fixture
def private_downloads(tmp_path, monkeypatch):
    directory = tmp_path / "downloads"
    directory.mkdir()
    original = downloader.TemporaryDirectory

    def temporary(**kwargs):
        return original(dir=directory, **kwargs)

    monkeypatch.setattr(downloader, "TemporaryDirectory", temporary)
    return directory


def download_service(handler, *, security=None, **config):
    calls = []

    async def tracked(request):
        calls.append(request)
        result = handler(request)
        return await result if asyncio.iscoroutine(result) else result

    return VideoDownloadService(
        source_settings(**config),
        security=security or public_security(),
        transport=httpx.MockTransport(tracked),
    ), calls


@pytest.mark.asyncio
async def test_download_is_streamed_private_and_removed_after_caller(private_downloads):
    stream = ChunkStream([MP4_HEADER[:8], MP4_HEADER[8:]])
    service, calls = download_service(
        lambda _: httpx.Response(
            200, headers={"Content-Type": "video/mp4"}, stream=stream
        )
    )
    async with service.download(authorized_media()) as path:
        assert path.read_bytes() == MP4_HEADER
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert stream.closed and len(calls) == 1
        assert calls[0].method == "GET"
        assert calls[0].headers["Accept-Encoding"] == "identity"
    assert not path.exists() and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_signed_query_survives_wire_request_without_logging(
    private_downloads, caplog
):
    url = "https://media.test/private-token/file.mp4?sig=A%2Fb%2B%3D&expires=42&x=1&x=2"
    service, calls = download_service(lambda _: video_response())
    async with service.download(authorized_media(url)):
        pass
    assert calls[0].url.query == b"sig=A%2Fb%2B%3D&expires=42&x=1&x=2"
    assert "private-token" not in caplog.text and "sig=" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Type": "text/html"},
        {"Content-Type": "image/jpeg"},
        {"Content-Type": "application/octet-stream"},
        {"Content-Encoding": "gzip"},
    ],
)
async def test_unapproved_content_type_or_encoding_is_rejected_without_reading(
    headers, private_downloads
):
    response = video_response(headers=headers)
    service, calls = download_service(lambda _: response)
    with pytest.raises(VideoDownloadFormatError):
        async with service.download(authorized_media()):
            pytest.fail("Invalid media cannot be passed to Video Processing")
    assert response.stream.reads == 0 and response.stream.closed
    assert len(calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,headers",
    [(b"<html>not a video</html>", {}), (MP4_HEADER, {"Content-Type": "video/webm"})],
)
async def test_declared_type_must_match_actual_container(
    body, headers, private_downloads
):
    service, _ = download_service(lambda _: video_response(body, headers=headers))
    with pytest.raises(VideoDownloadFormatError):
        async with service.download(authorized_media()):
            pass
    assert list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_content_length_over_limit_rejects_before_read(private_downloads):
    response = video_response(headers={"Content-Length": "33"})
    service, _ = download_service(lambda _: response, video_max_bytes=32)
    with pytest.raises(VideoDownloadTooLargeError):
        async with service.download(authorized_media()):
            pass
    assert response.stream.reads == 0 and response.stream.closed
    assert list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_unknown_length_stops_stream_immediately_after_size_limit(
    private_downloads,
):
    stream = ChunkStream([MP4_HEADER, b"x" * 64, b"must-not-be-read"])
    service, calls = download_service(
        lambda _: httpx.Response(
            200, headers={"Content-Type": "video/mp4"}, stream=stream
        ),
        video_max_bytes=40,
    )
    with pytest.raises(VideoDownloadTooLargeError):
        async with service.download(authorized_media()):
            pass
    assert stream.reads == 2 and stream.closed
    assert len(calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_exact_size_boundary_is_accepted(private_downloads):
    service, _ = download_service(
        lambda _: video_response(headers={"Content-Length": str(len(MP4_HEADER))}),
        video_max_bytes=len(MP4_HEADER),
    )
    async with service.download(authorized_media()) as path:
        assert path.stat().st_size == len(MP4_HEADER)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "length", ["invalid", "-1", "0", "999999999999999999999999", "16", "64"]
)
async def test_invalid_or_inconsistent_length_is_rejected(length, private_downloads):
    service, calls = download_service(
        lambda _: video_response(headers={"Content-Length": length})
    )
    with pytest.raises(
        (VideoDownloadError, VideoDownloadFormatError, VideoDownloadTooLargeError)
    ):
        async with service.download(authorized_media()):
            pass
    assert len(calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "location",
    [
        "https://127.0.0.1/video",
        "https://[::1]/video",
        "https://media.test.evil.test/video",
        "http://media.test/video",
        "https://user:pass@media.test/video",
        "https://[invalid/video",
        " https://media.test/video",
        "https://media.test/\\video",
    ],
)
async def test_redirect_is_revalidated_before_next_get(location, private_downloads):
    service, calls = download_service(
        lambda _: httpx.Response(302, headers={"Location": location})
    )
    with pytest.raises(VideoSourceError):
        async with service.download(authorized_media()):
            pass
    assert len(calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_same_host_dns_rebinding_on_redirect_is_blocked(private_downloads):
    dns_calls = []

    async def dns(host):
        dns_calls.append(host)
        return [PUBLIC_IP] if len(dns_calls) == 1 else ["169.254.169.254"]

    service, calls = download_service(
        lambda _: httpx.Response(302, headers={"Location": "/next.mp4"}),
        security=VideoSourceSecurity(dns),
    )
    with pytest.raises(VideoSourceSecurityError):
        async with service.download(authorized_media()):
            pass
    assert len(calls) == 1 and len(dns_calls) == 2
    assert list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_redirect_limit_has_exact_number_of_gets_and_no_retry(private_downloads):
    service, calls = download_service(
        lambda _: httpx.Response(307, headers={"Location": "/again"}),
        video_download_max_redirects=2,
    )
    with pytest.raises(VideoDownloadRedirectError):
        async with service.download(authorized_media()):
            pass
    assert len(calls) == 3 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_credential_headers_never_cross_hosts_or_reappear_on_return(
    private_downloads,
):
    contract = fixture_contract(
        hosts={"media.test", "cdn.test"},
        credential_host="media.test",
        headers=(("Authorization", SecretStr("Bearer fixture-only-authorization")),),
    )

    def handler(request):
        if request.url.host == "media.test" and request.url.path == "/video.mp4":
            return httpx.Response(302, headers={"Location": "https://cdn.test/next"})
        if request.url.host == "cdn.test":
            return httpx.Response(302, headers={"Location": "https://media.test/final"})
        return video_response(headers={"Set-Cookie": "fixture-cookie=private"})

    service, calls = download_service(handler)
    async with service.download(authorized_media(contract=contract)):
        pass
    assert len(calls) == 3
    assert calls[0].headers["Authorization"] == "Bearer fixture-only-authorization"
    assert all("Authorization" not in request.headers for request in calls[1:])
    assert all("Cookie" not in request.headers for request in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 503])
async def test_http_errors_are_sanitized_and_not_retried(status, private_downloads):
    service, calls = download_service(
        lambda _: httpx.Response(status, text="private source response")
    )
    with pytest.raises(VideoDownloadError) as caught:
        async with service.download(authorized_media()):
            pass
    assert "private" not in str(caught.value)
    assert len(calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_deadline_or_cancellation_closes_stream_and_removes_partial_file(
    cancel, private_downloads
):
    entered = asyncio.Event()

    class PausedStream(ChunkStream):
        async def __aiter__(self):
            yield MP4_HEADER + b"x" * (65536 - len(MP4_HEADER))
            entered.set()
            await asyncio.Event().wait()

    stream = PausedStream([])
    service, calls = download_service(
        lambda _: httpx.Response(
            200, headers={"Content-Type": "video/mp4"}, stream=stream
        ),
        video_download_timeout=0.1 if not cancel else 60,
    )

    async def download():
        async with service.download(authorized_media()):
            pytest.fail("An unfinished download must not reach the caller")

    task = asyncio.create_task(download())
    await asyncio.wait_for(entered.wait(), 1)
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else VideoDownloadTimeoutError):
        await task
    assert stream.closed and len(calls) == 1
    assert list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("redirect", [False, True])
async def test_deadline_or_cancellation_during_close_never_yields_download(
    cancel, redirect, private_downloads
):
    closing, release = asyncio.Event(), asyncio.Event()
    yielded = False

    class PausedCloseStream(ChunkStream):
        async def aclose(self):
            closing.set()
            await release.wait()
            await super().aclose()

    stream = PausedCloseStream([MP4_HEADER])

    def handler(request):
        if request.url.path == "/video.mp4":
            return httpx.Response(
                302 if redirect else 200,
                headers={
                    "Content-Type": "video/mp4",
                    "Location": "/final.mp4",
                },
                stream=stream,
            )
        return video_response()

    service, calls = download_service(
        handler,
        video_download_timeout=60 if cancel else 0.05,
    )

    async def download():
        nonlocal yielded
        async with service.download(authorized_media()):
            yielded = True

    task = asyncio.create_task(download())
    try:
        await asyncio.wait_for(closing.wait(), 1)
        if cancel:
            task.cancel()
        else:
            await asyncio.sleep(0.1)
        release.set()
        with pytest.raises(
            asyncio.CancelledError if cancel else VideoDownloadTimeoutError
        ):
            await asyncio.wait_for(task, 1)
    finally:
        release.set()
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert not yielded and stream.closed and len(calls) == 1
    assert list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_transport_closes_even_when_response_close_fails(private_downloads):
    class FailingCloseStream(ChunkStream):
        async def aclose(self):
            await super().aclose()
            raise httpx.ReadError("private source close failure")

    stream = FailingCloseStream([MP4_HEADER])

    class ClosingTransport(httpx.MockTransport):
        closed = False

        async def aclose(self):
            self.closed = True

    transport = ClosingTransport(
        lambda _: httpx.Response(
            200, headers={"Content-Type": "video/mp4"}, stream=stream
        )
    )
    service = VideoDownloadService(
        source_settings(), security=public_security(), transport=transport
    )
    with pytest.raises(VideoDownloadError) as caught:
        async with service.download(authorized_media()):
            pytest.fail("A failed close must not pass the download to recognition")
    assert "private" not in str(caught.value)
    assert stream.closed and transport.closed
    assert list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_connection_timeout_is_not_retried(private_downloads):
    def handler(request):
        raise httpx.ConnectTimeout("private signed URL", request=request)

    service, calls = download_service(handler)
    with pytest.raises(VideoDownloadTimeoutError):
        async with service.download(authorized_media()):
            pass
    assert len(calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_shared_concurrency_and_queue_deadline_do_not_leak_permits(
    private_downloads,
):
    service, calls = download_service(lambda _: video_response())
    second, second_calls = download_service(
        lambda _: video_response(), video_download_timeout=0.02
    )
    async with service.download(authorized_media()):
        with pytest.raises(VideoDownloadTimeoutError):
            async with second.download(authorized_media()):
                pass
        assert len(calls) == 1 and second_calls == []
    async with second.download(authorized_media()):
        pass
    assert len(second_calls) == 1 and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_disabled_download_and_unapproved_host_never_make_requests(
    private_downloads,
):
    service, calls = download_service(
        lambda _: video_response(), video_url_enabled=False
    )
    with pytest.raises(VideoURLDisabledError):
        async with service.download(authorized_media()):
            pass
    service.settings = source_settings()
    with pytest.raises(VideoSourceSecurityError):
        async with service.download(
            replace(authorized_media(), url="https://evil.test/video.mp4")
        ):
            pass
    assert calls == [] and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_dns_deadline_happens_before_http_and_cleans_temp(private_downloads):
    async def blocked_dns(host):
        await asyncio.Event().wait()

    service, calls = download_service(
        lambda _: video_response(),
        security=VideoSourceSecurity(blocked_dns),
        video_download_timeout=0.02,
    )
    with pytest.raises(VideoDownloadTimeoutError):
        async with service.download(authorized_media()):
            pass
    assert calls == [] and list(private_downloads.iterdir()) == []


@pytest.mark.asyncio
async def test_credentials_are_scoped_to_explicit_host_even_on_initial_request(
    private_downloads,
):
    contract = fixture_contract(
        hosts={"media.test", "cdn.test"},
        credential_host="media.test",
        headers=(("Authorization", SecretStr("Bearer fixture-only-authorization")),),
    )
    service, calls = download_service(lambda _: video_response())
    async with service.download(
        authorized_media("https://cdn.test/video.mp4", contract=contract)
    ):
        pass
    assert "Authorization" not in calls[0].headers


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,headers",
    [(b"", {}), (MP4_HEADER, [("Content-Length", "32"), ("Content-Length", "32")])],
)
async def test_empty_body_or_duplicate_content_length_is_rejected(
    body, headers, private_downloads
):
    stream = ChunkStream([body])
    response_headers = [
        ("Content-Type", "video/mp4"),
        *list(headers.items() if isinstance(headers, dict) else headers),
    ]
    service, _ = download_service(
        lambda _: httpx.Response(200, headers=response_headers, stream=stream)
    )
    with pytest.raises(VideoDownloadError):
        async with service.download(authorized_media()):
            pass
    assert stream.closed and list(private_downloads.iterdir()) == []


def test_custom_transport_cannot_replace_the_peer_checked_transport():
    with pytest.raises(VideoSourceSecurityError):
        VideoDownloadService(source_settings(), transport=httpx.AsyncHTTPTransport())
