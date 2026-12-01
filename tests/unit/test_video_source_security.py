import ssl

import httpcore
import httpx
import pytest

from backend.app.services.media.sources.exceptions import (
    VideoDownloadTimeoutError,
    VideoSourceSecurityError,
)
from backend.app.services.media.sources.security import (
    PeerCheckedStream,
    PinnedDestination,
    PinnedHTTPTransport,
    PinnedNetworkBackend,
    VideoSourceSecurity,
    public_ip,
    system_dns,
)
from tests.fixtures.video_sources import PUBLIC_IP


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.1.1",
        "192.168.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.100.100.200",
        "100.64.0.1",
        "192.0.2.1",
        "224.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fc00::1",
        "fec0::1",
        "feff::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:93.184.216.34",
        "64:ff9b::a00:1",
        "2002:7f00:1::",
        "2001:db8::1",
        "fe80::1%eth0",
        "not an IP",
    ],
)
def test_private_reserved_metadata_and_tunnel_addresses_are_blocked(address):
    with pytest.raises(VideoSourceSecurityError):
        public_ip(address)


@pytest.mark.parametrize("address", [PUBLIC_IP, "2606:4700:4700::1111"])
def test_public_unicast_addresses_are_accepted(address):
    assert public_ip(address) == address


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "addresses",
    [[], [PUBLIC_IP, "127.0.0.1"], [PUBLIC_IP, "fec0::1"], ["::1"], [PUBLIC_IP] * 17],
)
async def test_all_dns_answers_are_checked(addresses):
    async def dns(host):
        return addresses

    with pytest.raises(VideoSourceSecurityError):
        await VideoSourceSecurity(dns).pin(
            "https://media.test/video", frozenset({"media.test"})
        )


@pytest.mark.asyncio
async def test_unapproved_host_is_rejected_before_dns():
    async def dns(host):
        pytest.fail("Unapproved hosts must not even be resolved")

    with pytest.raises(VideoSourceSecurityError):
        await VideoSourceSecurity(dns).pin(
            "https://media.test.evil.test/video", frozenset({"media.test"})
        )


class SocketStream(httpcore.AsyncNetworkStream):
    def __init__(self, *, peer=(PUBLIC_IP, 443), tls_peer=None):
        self.peer = peer
        self.tls_peer = tls_peer
        self.closed = False
        self.writes = []
        self.tls_hosts = []
        self.response = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK"

    async def read(self, max_bytes, timeout=None):
        chunk, self.response = self.response[:max_bytes], self.response[max_bytes:]
        return chunk

    async def write(self, buffer, timeout=None):
        self.writes.append(buffer)

    async def aclose(self):
        self.closed = True

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        assert ssl_context.check_hostname
        assert ssl_context.verify_mode == ssl.CERT_REQUIRED
        self.tls_hosts.append(server_hostname)
        if self.tls_peer is not None:
            self.peer = self.tls_peer
        return self

    def get_extra_info(self, info):
        return self.peer if info == "server_addr" else None


class SocketBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, stream):
        self.stream = stream
        self.connections = []

    async def connect_tcp(
        self, host, port, timeout=None, local_address=None, socket_options=None
    ):
        self.connections.append((host, port))
        return self.stream


@pytest.mark.asyncio
async def test_pinned_connection_uses_numeric_ip_original_sni_and_verified_peer(
    monkeypatch, caplog
):
    dns_calls = []

    async def rebinding_dns(host):
        dns_calls.append(host)
        return [PUBLIC_IP] if len(dns_calls) == 1 else ["127.0.0.1"]

    destination = await VideoSourceSecurity(rebinding_dns).pin(
        "https://media.test/private?sig=private-signature", frozenset({"media.test"})
    )
    stream = SocketStream()
    backend = SocketBackend(stream)
    # Neither a proxy nor an environment CA file may redirect this transport.
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1234")
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/environment-ca.pem")
    transport = PinnedHTTPTransport(destination, backend=backend)
    response = await transport.handle_async_request(
        httpx.Request("GET", "https://media.test/private?sig=private-signature")
    )
    assert await response.aread() == b"OK"
    await response.aclose()
    await transport.aclose()
    assert dns_calls == ["media.test"]
    assert backend.connections == [(PUBLIC_IP, 443)]
    assert stream.tls_hosts == ["media.test"]
    assert b"Host: media.test" in b"".join(stream.writes)
    assert "private-signature" not in caplog.text
    assert stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "peer",
    [
        ("127.0.0.1", 443),
        ("169.254.169.254", 443),
        ("::1", 443),
        ("1.1.1.1", 443),
        (PUBLIC_IP, 80),
        None,
    ],
)
async def test_connected_peer_must_match_pin_before_tls_or_http(peer):
    stream = SocketStream(peer=peer)
    backend = PinnedNetworkBackend(
        PinnedDestination("media.test", PUBLIC_IP), SocketBackend(stream)
    )
    with pytest.raises(VideoSourceSecurityError):
        await backend.connect_tcp("media.test", 443)
    assert stream.closed and stream.writes == [] and stream.tls_hosts == []


@pytest.mark.asyncio
async def test_peer_is_checked_again_after_tls():
    stream = SocketStream(tls_peer=("127.0.0.1", 443))
    backend = PinnedNetworkBackend(
        PinnedDestination("media.test", PUBLIC_IP), SocketBackend(stream)
    )
    connected = await backend.connect_tcp("media.test", 443)
    with pytest.raises(VideoSourceSecurityError):
        await connected.start_tls(
            httpx.create_ssl_context(trust_env=False), "media.test"
        )
    assert stream.closed and not stream.writes


@pytest.mark.asyncio
async def test_backend_cannot_connect_other_host_port_or_unix_socket():
    raw = SocketBackend(SocketStream())
    backend = PinnedNetworkBackend(PinnedDestination("media.test", PUBLIC_IP), raw)
    for host, port in [("evil.test", 443), ("media.test", 80)]:
        with pytest.raises(VideoSourceSecurityError):
            await backend.connect_tcp(host, port)
    with pytest.raises(VideoSourceSecurityError):
        await backend.connect_unix_socket("/private/socket")
    assert raw.connections == []


@pytest.mark.asyncio
async def test_tls_hostname_cannot_be_changed():
    stream = SocketStream()
    checked = PeerCheckedStream(stream, PinnedDestination("media.test", PUBLIC_IP))
    with pytest.raises(VideoSourceSecurityError):
        await checked.start_tls(httpx.create_ssl_context(trust_env=False), "evil.test")
    assert stream.closed and not stream.tls_hosts


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url,method",
    [
        ("http://media.test:443/video", "GET"),
        ("https://evil.test/video", "GET"),
        ("https://media.test/video", "POST"),
    ],
)
async def test_transport_rejects_wrong_protocol_host_and_non_get(url, method):
    backend = SocketBackend(SocketStream())
    transport = PinnedHTTPTransport(
        PinnedDestination("media.test", PUBLIC_IP), backend=backend
    )
    try:
        with pytest.raises(VideoSourceSecurityError):
            await transport.handle_async_request(httpx.Request(method, url))
    finally:
        await transport.aclose()
    assert backend.connections == []


@pytest.mark.asyncio
async def test_system_dns_uses_mocked_socket_records_only(monkeypatch):
    import asyncio
    import socket
    from unittest.mock import AsyncMock

    lookup = AsyncMock(
        return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 443)),
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                ("2606:4700:4700::1111", 443, 0, 0),
            ),
        ]
    )
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    assert await system_dns("media.test") == (PUBLIC_IP, "2606:4700:4700::1111")
    lookup.assert_awaited_once_with(
        "media.test", 443, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["connect", "body"])
async def test_low_level_timeout_is_sanitized_without_reconnect(phase):
    class TimeoutStream(SocketStream):
        async def read(self, max_bytes, timeout=None):
            if not self.response:
                raise httpcore.ReadTimeout("private signed path")
            return await super().read(max_bytes, timeout)

    stream = TimeoutStream()
    stream.response = b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nO"

    class TimeoutBackend(SocketBackend):
        async def connect_tcp(
            self, host, port, timeout=None, local_address=None, socket_options=None
        ):
            result = await super().connect_tcp(
                host, port, timeout, local_address, socket_options
            )
            if phase == "connect":
                raise httpcore.ConnectTimeout("private source endpoint")
            return result

    backend = TimeoutBackend(stream)
    transport = PinnedHTTPTransport(
        PinnedDestination("media.test", PUBLIC_IP), backend=backend
    )
    response = None
    try:
        with pytest.raises(VideoDownloadTimeoutError) as caught:
            response = await transport.handle_async_request(
                httpx.Request("GET", "https://media.test/video")
            )
            await response.aread()
        assert "private" not in str(caught.value)
    finally:
        if response is not None:
            await response.aclose()
        await transport.aclose()
    assert len(backend.connections) == 1
