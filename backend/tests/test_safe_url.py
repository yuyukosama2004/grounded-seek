from ipaddress import ip_network

import pytest

from app.readers.safe_url import URLBlockedError, canonicalize_url, validate_public_url


def test_canonicalize_url_removes_tracking_parameters_and_fragments() -> None:
    assert canonicalize_url("HTTPS://Example.COM/article?utm_source=x&keep=yes#section") == (
        "https://example.com/article?keep=yes"
    )


@pytest.mark.asyncio
async def test_validate_public_url_allows_public_resolution() -> None:
    await validate_public_url(
        "https://example.com/article",
        resolver=lambda host, port: ["93.184.216.34"],
    )


@pytest.mark.asyncio
async def test_validate_public_url_blocks_private_resolution() -> None:
    with pytest.raises(URLBlockedError, match="non-public"):
        await validate_public_url(
            "https://example.com/article",
            resolver=lambda host, port: ["127.0.0.1"],
        )


@pytest.mark.asyncio
async def test_validate_public_url_allows_only_an_explicitly_trusted_proxy_network() -> None:
    await validate_public_url(
        "https://example.com/article",
        resolver=lambda host, port: ["198.18.0.36"],
        trusted_proxy_network=ip_network("198.18.0.0/15"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "data:text/plain,secret",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/",
    ],
)
async def test_validate_public_url_blocks_unsafe_targets(url: str) -> None:
    with pytest.raises(URLBlockedError):
        await validate_public_url(url)
