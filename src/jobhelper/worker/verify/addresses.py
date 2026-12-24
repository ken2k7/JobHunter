"""Only public internet addresses may be opened (SPEC.md Section 11.3)."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Iterable
from urllib.parse import urlsplit

import httpcore

from jobhelper.worker.sources.web import FetchError

Resolver = Callable[[str, int], Awaitable[list[str]]]
Allowed = Callable[[str], bool]

_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def is_public(address: str) -> bool:
    """False for local, private, reserved and unreadable addresses."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # Some IPv6 addresses only carry an IPv4 address inside them.
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is None and ip in _NAT64:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return is_public(str(inner))
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


async def resolve(host: str, port: int) -> list[str]:
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise FetchError("network", "The website's name was not found") from error
    return list(dict.fromkeys(str(item[4][0]) for item in found))


def split_host(url: str) -> tuple[str, int]:
    """The host and port of an allowed address."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise FetchError("unsafe_address", "The address cannot be read") from None
    if parts.scheme not in {"http", "https"} or not host:
        raise FetchError("unsafe_address", "Only http and https pages can be opened")
    if parts.username is not None or parts.password is not None:
        raise FetchError("unsafe_address", "The address contains a sign-in name")
    return host.lower(), port or (443 if parts.scheme == "https" else 80)


async def checked_addresses(
    host: str, port: int, resolver: Resolver = resolve, allowed: Allowed = is_public
) -> list[str]:
    """Every address must be public. One private address is enough to refuse the host."""
    addresses = await resolver(host, port)
    if not addresses:
        raise FetchError("network", "The website's name was not found")
    if not all(allowed(address) for address in addresses):
        raise FetchError("unsafe_address", "The website uses a private network address")
    return addresses


class CheckedBackend(httpcore.AsyncNetworkBackend):
    """Connects to exactly the address that was checked.

    Checking the name first and letting the connection look it up again would allow a website
    to answer with a private address the second time.
    """

    def __init__(self, resolver: Resolver = resolve, allowed: Allowed = is_public) -> None:
        self._inner = httpcore.AnyIOBackend()
        self._resolver = resolver
        self._allowed = allowed

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        addresses = await checked_addresses(host, port, self._resolver, self._allowed)
        problem: Exception | None = None
        for address in addresses[:3]:
            try:
                return await self._inner.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                problem = error
        raise problem or httpcore.ConnectError("No address answered")

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise FetchError("unsafe_address", "Only websites can be opened")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)
