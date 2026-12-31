"""Unit tests for URL validation, SSRF protection, and DNS rebinding checks."""

from __future__ import annotations

import asyncio
import socket

import pytest
from app.security.url_validator import (
    URLValidationError,
    extract_first_url,
    is_ip_blocked,
    resolve_and_validate_url,
    validate_url_syntax,
)


def test_extract_first_url() -> None:
    assert extract_first_url("Mana video: https://example.com/a.mp4.") == "https://example.com/a.mp4"
    assert extract_first_url("no url here") is None
    assert extract_first_url("") is None


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.5",
        "192.168.1.10",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
        "fc00::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
        "not-an-ip",
    ],
)
def test_blocked_ips(ip: str) -> None:
    assert is_ip_blocked(ip) is True


def test_public_ips_allowed() -> None:
    assert is_ip_blocked("93.184.216.34") is False
    assert is_ip_blocked("1.1.1.1") is False


@pytest.mark.parametrize(
    "url,expected_code",
    [
        ("ftp://example.com/video.mp4", "INVALID_URL"),
        ("file:///etc/passwd", "INVALID_URL"),
        ("javascript:alert(1)", "INVALID_URL"),
        ("http://localhost/video.mp4", "BLOCKED_URL"),
        ("http://127.0.0.1/video.mp4", "BLOCKED_URL"),
        ("http://169.254.169.254/latest/meta-data/", "BLOCKED_URL"),
        ("http://metadata.google.internal/computeMetadata/v1/", "BLOCKED_URL"),
        ("http://user:pass@example.com/video.mp4", "BLOCKED_URL"),
        ("http://10.0.0.5:8080/a.mp4", "BLOCKED_URL"),
        ("http://[::1]/a.mp4", "BLOCKED_URL"),
        ("http://intranet/a.mp4", "INVALID_URL"),
    ],
)
def test_validate_url_syntax_rejects_unsafe(url: str, expected_code: str) -> None:
    with pytest.raises(URLValidationError) as exc_info:
        validate_url_syntax(url)
    assert exc_info.value.error_code == expected_code


def test_allowlist_enforcement() -> None:
    validated = validate_url_syntax("https://cdn.example.com/v.mp4#frag", allowed_domains=["example.com"])
    assert validated.normalized_url == "https://cdn.example.com/v.mp4"

    with pytest.raises(URLValidationError) as exc_info:
        validate_url_syntax("https://evil.org/v.mp4", allowed_domains=["example.com"])
    assert exc_info.value.error_code == "DOMAIN_NOT_ALLOWED"


async def test_dns_rebinding_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo(host, port, family=0, type=0):  # type: ignore[no-untyped-def]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(URLValidationError) as exc_info:
        await resolve_and_validate_url("https://rebind.example.com/video.mp4")
    assert exc_info.value.error_code == "BLOCKED_URL"


async def test_dns_public_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo(host, port, family=0, type=0):  # type: ignore[no-untyped-def]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    result = await resolve_and_validate_url("https://public.example.com/video.mp4")
    assert result.resolved_ips == ("93.184.216.34",)
