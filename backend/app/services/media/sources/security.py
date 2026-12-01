"""Exact-host policy, public DNS pinning and verification of the connected peer."""

import asyncio
import ipaddress
import re
import socket
import ssl
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpcore
import httpx
from pydantic import SecretStr

from backend.app.services.media._runtime import finish
from backend.app.services.media.sources.exceptions import (
    VideoDownloadError,
    VideoDownloadTimeoutError,
    VideoSourceContractError,
    VideoSourceSecurityError,
    VideoURLValidationError,
)
from backend.app.services.media.sources.schemas import SourceContract

DNSResolver = Callable[[str], Awaitable[Sequence[str]]]
SocketOption = (
    tuple[int, int, int]
    | tuple[int, int, bytes | bytearray]
    | tuple[int, int, None, int]
)
_TRANSITION_NETWORKS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)


def canonical_hostname(host: str) -> str:
    if not isinstance(host, str) or not host.isascii() or host.endswith("."):
        raise VideoSourceSecurityError()
    host = host.lower()
    if len(host) > 253 or "." not in host:
        raise VideoSourceSecurityError()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        # Media grants use DNS names; literal IP URLs are not accepted either.
        raise VideoSourceSecurityError()
    if any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in host.split(".")
    ) or host.endswith((".localhost", ".local", ".internal")):
        raise VideoSourceSecurityError()
    return host


def parse_https_url(url: str) -> tuple[str, str]:
    if (
        not isinstance(url, str)
        or not 1 <= len(url) <= 8192
        or not url.isascii()
        or "\\" in url
        or any(ord(char) <= 32 or ord(char) == 127 for char in url)
        or re.search(r"%(?![0-9a-fA-F]{2})", url)
    ):
        raise VideoURLValidationError()
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or parts.port not in (None, 443)
        ):
            raise VideoURLValidationError()
        host = canonical_hostname(parts.hostname or "")
    except ValueError:
        raise VideoURLValidationError() from None
    authority = host if parts.port is None else f"{host}:443"
    return urlunsplit(("https", authority, parts.path or "/", parts.query, "")), host


def validate_url(url: str, allowed_hosts: frozenset[str]) -> tuple[str, str]:
    normalized, host = parse_https_url(url)
    if host not in allowed_hosts:
        raise VideoSourceSecurityError()
    return normalized, host


def validate_contract(contract: SourceContract) -> None:
    if (
        not contract.contract_reference.strip()
        or not contract.permission_reference.strip()
        or not contract.allowed_media_hosts
        or len(contract.allowed_media_hosts) > 32
    ):
        raise VideoSourceContractError()
    for host in contract.allowed_media_hosts:
        if canonical_hostname(host) != host:
            raise VideoSourceContractError()
    if (
        contract.headers
        and contract.credential_host not in contract.allowed_media_hosts
    ):
        raise VideoSourceContractError()
    seen: set[str] = set()
    for name, secret in contract.headers:
        name = name.lower()
        if name not in {"authorization", "x-api-key"} or name in seen:
            raise VideoSourceContractError()
        if not isinstance(secret, SecretStr):
            raise VideoSourceContractError()
        value = secret.get_secret_value()
        if (
            not value
            or len(value) > 4096
            or any(ord(char) < 32 or ord(char) > 126 for char in value)
        ):
            raise VideoSourceContractError()
        seen.add(name)


def public_ip(value: str) -> str:
    try:
        if not isinstance(value, str) or "%" in value:
            raise ValueError
        address = ipaddress.ip_address(value)
    except ValueError:
        raise VideoSourceSecurityError() from None
    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or isinstance(address, ipaddress.IPv6Address)
        and (
            address.is_site_local
            or address.ipv4_mapped is not None
            or address.sixtofour is not None
            or address.teredo is not None
            or any(address in network for network in _TRANSITION_NETWORKS)
        )
    ):
        raise VideoSourceSecurityError()
    return str(address)


async def system_dns(host: str) -> Sequence[str]:
    answers = await asyncio.get_running_loop().getaddrinfo(
        host, 443, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
    )
    return tuple(dict.fromkeys(str(answer[4][0]) for answer in answers))


@dataclass(frozen=True)
class PinnedDestination:
    hostname: str
    ip: str


class VideoSourceSecurity:
    def __init__(self, dns_resolver: DNSResolver = system_dns) -> None:
        self.dns_resolver = dns_resolver

    async def pin(self, url: str, allowed_hosts: frozenset[str]) -> PinnedDestination:
        _, host = validate_url(url, allowed_hosts)
        try:
            addresses = await self.dns_resolver(host)
        except OSError:
            raise VideoSourceSecurityError() from None
        if not addresses or len(addresses) > 16:
            raise VideoSourceSecurityError()
        # Reject mixed public/private answers, rather than just selecting a safe one.
        validated = [public_ip(address) for address in addresses]
        return PinnedDestination(host, validated[0])


def _verify_peer(
    stream: httpcore.AsyncNetworkStream, destination: PinnedDestination
) -> None:
    peer = stream.get_extra_info("server_addr")
    if (
        not isinstance(peer, tuple)
        or len(peer) < 2
        or peer[1] != 443
        or not isinstance(peer[0], str)
        or public_ip(peer[0]) != destination.ip
    ):
        raise VideoSourceSecurityError()


class PeerCheckedStream(httpcore.AsyncNetworkStream):
    def __init__(
        self, stream: httpcore.AsyncNetworkStream, destination: PinnedDestination
    ):
        self.stream = stream
        self.destination = destination

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return await self.stream.read(max_bytes, timeout)

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        await self.stream.write(buffer, timeout)

    async def aclose(self) -> None:
        await self.stream.aclose()

    def get_extra_info(self, info: str) -> Any:
        return self.stream.get_extra_info(info)

    async def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.AsyncNetworkStream:
        secured = self.stream
        try:
            if server_hostname != self.destination.hostname:
                raise VideoSourceSecurityError()
            secured = await self.stream.start_tls(ssl_context, server_hostname, timeout)
            _verify_peer(secured, self.destination)
        except BaseException:
            await finish(asyncio.create_task(secured.aclose()))
            raise
        return PeerCheckedStream(secured, self.destination)


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    def __init__(
        self,
        destination: PinnedDestination,
        backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self.destination = PinnedDestination(
            canonical_hostname(destination.hostname), public_ip(destination.ip)
        )
        self.backend = backend or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        if (
            host != self.destination.hostname
            or port != 443
            or local_address is not None
        ):
            raise VideoSourceSecurityError()
        # Connect to the already approved numeric address: no second hostname DNS lookup.
        stream = await self.backend.connect_tcp(
            self.destination.ip, port, timeout=timeout, socket_options=socket_options
        )
        try:
            _verify_peer(stream, self.destination)
        except BaseException:
            await finish(asyncio.create_task(stream.aclose()))
            raise
        return PeerCheckedStream(stream, self.destination)

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[SocketOption] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise VideoSourceSecurityError()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class _CoreResponseStream(httpx.AsyncByteStream):
    def __init__(self, response: httpcore.Response) -> None:
        self.response = response

    async def __aiter__(self):
        try:
            async for chunk in self.response.aiter_stream():
                yield chunk
        except httpcore.TimeoutException:
            raise VideoDownloadTimeoutError() from None
        except (httpcore.NetworkError, httpcore.ProtocolError):
            raise VideoDownloadError() from None

    async def aclose(self) -> None:
        await self.response.aclose()


class PinnedHTTPTransport(httpx.AsyncBaseTransport):
    """No proxies, env credentials, redirects, cookies, retries or signed-URL logs.

    Called directly, without AsyncClient's request URL logging/cookie handling.
    TLS retains the original hostname/SNI and validates the normal CA chain.
    """

    def __init__(
        self,
        destination: PinnedDestination,
        *,
        backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self.destination = destination
        self.pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(trust_env=False),
            max_connections=1,
            max_keepalive_connections=0,
            http2=False,
            retries=0,
            network_backend=PinnedNetworkBackend(destination, backend),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if (
            request.method != "GET"
            or request.url.scheme != "https"
            or request.url.port not in (None, 443)
            or request.url.host != self.destination.hostname
        ):
            raise VideoSourceSecurityError()
        try:
            response = await self.pool.handle_async_request(
                httpcore.Request(
                    method=b"GET",
                    url=httpcore.URL(
                        scheme=request.url.raw_scheme,
                        host=request.url.raw_host,
                        port=request.url.port,
                        target=request.url.raw_path,
                    ),
                    headers=request.headers.raw,
                    extensions=request.extensions,
                )
            )
        except httpcore.TimeoutException:
            raise VideoDownloadTimeoutError() from None
        except (httpcore.NetworkError, httpcore.ProtocolError):
            raise VideoDownloadError() from None
        return httpx.Response(
            response.status,
            headers=response.headers,
            stream=_CoreResponseStream(response),
            extensions=response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        await self.pool.aclose()
