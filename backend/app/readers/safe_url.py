import asyncio
import ipaddress
import socket
from collections.abc import Callable, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain"}
TRACKING_PARAMETERS = {"ref", "spm"}
Resolver = Callable[[str, int], Iterable[str]]
Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class URLBlockedError(ValueError):
    """Raised when a URL could reach a local or otherwise unsafe address."""


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(url)
    hostname = parsed.hostname.lower() if parsed.hostname else ""
    netloc = hostname
    if parsed.port is not None:
        netloc = f"{hostname}:{parsed.port}"
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.startswith("utm_") and key not in TRACKING_PARAMETERS
        ],
        doseq=True,
    )
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme.lower(), netloc, path, query, ""))


def _resolve_host(hostname: str, port: int) -> list[str]:
    records = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    return list({record[4][0] for record in records})


async def validate_public_url(
    url: str,
    *,
    resolver: Resolver | None = None,
    trusted_proxy_network: Network | None = None,
) -> None:
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
    except ValueError as exc:
        raise URLBlockedError("invalid URL") from exc

    if parsed.scheme not in {"http", "https"}:
        raise URLBlockedError("only HTTP and HTTPS URLs are allowed")
    if not hostname:
        raise URLBlockedError("URL host is required")
    if parsed.username or parsed.password:
        raise URLBlockedError("URLs containing credentials are not allowed")
    if hostname.lower() in BLOCKED_HOSTNAMES:
        raise URLBlockedError("localhost is not allowed")

    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise URLBlockedError("invalid URL port") from exc
    resolve = resolver or _resolve_host
    try:
        addresses = await asyncio.to_thread(resolve, hostname, port)
    except OSError as exc:
        raise URLBlockedError("URL host could not be resolved") from exc

    if not addresses:
        raise URLBlockedError("URL host did not resolve to an address")
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global and (trusted_proxy_network is None or ip not in trusted_proxy_network):
            raise URLBlockedError("non-public IP addresses are not allowed")
