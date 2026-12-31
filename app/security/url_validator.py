"""Strict URL validation with SSRF and DNS rebinding protection."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)

BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)

BLOCKED_SUFFIXES: tuple[str, ...] = (
    ".localhost",
    ".local",
    ".internal",
    ".arpa",
)

ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})

MAX_URL_LENGTH = 2048


class URLValidationError(ValueError):
    """Raised when a URL fails syntax, policy, or security validation."""

    def __init__(self, message: str, error_code: str = "INVALID_URL") -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class ValidatedURL:
    """Result of passing static and DNS-level URL security validation."""

    original_url: str
    normalized_url: str
    scheme: str
    hostname: str
    port: int
    resolved_ips: tuple[str, ...] = ()


def extract_first_url(text: str | None) -> str | None:
    """Extract the first HTTP/HTTPS URL candidate from a Telegram message."""
    if not text:
        return None
    match = URL_EXTRACT_RE.search(text.strip())
    if not match:
        return None
    return match.group(0).rstrip(".,;:!?")


def is_ip_blocked(ip_str: str) -> bool:
    """Return True if an IP address is private, loopback, link-local, reserved, or metadata."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True

    # Unwrap IPv4-mapped IPv6 addresses like ::ffff:127.0.0.1
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _host_matches_allowlist(hostname: str, allowed_domains: Iterable[str]) -> bool:
    allowed = [d.strip().lower().lstrip(".") for d in allowed_domains if d.strip()]
    if not allowed:
        return True
    host_l = hostname.lower().rstrip(".")
    return any(host_l == domain or host_l.endswith(f".{domain}") for domain in allowed)


def validate_url_syntax(
    raw_url: str,
    allowed_domains: Iterable[str] = (),
) -> ValidatedURL:
    """Perform fast synchronous URL validation (scheme, host, credentials, allowlist, IP literal).

    Safe to call inside Telegram update handlers for sub-millisecond rejection.
    """
    if not raw_url or not isinstance(raw_url, str):
        raise URLValidationError("URL cannot be empty", "INVALID_URL")

    url = raw_url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise URLValidationError("URL exceeds maximum allowed length", "INVALID_URL")

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise URLValidationError("URL contains control characters", "INVALID_URL")

    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise URLValidationError(f"Malformed URL: {exc}", "INVALID_URL") from exc

    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise URLValidationError(
            f"Unsupported URL scheme: {scheme or 'none'}",
            "INVALID_URL",
        )

    if parsed.username is not None or parsed.password is not None:
        raise URLValidationError(
            "URLs with embedded credentials are not allowed",
            "BLOCKED_URL",
        )

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise URLValidationError("URL is missing a hostname", "INVALID_URL")

    # Block obvious local / metadata hostnames
    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(BLOCKED_SUFFIXES):
        raise URLValidationError(f"Blocked hostname: {hostname}", "BLOCKED_URL")

    # Validate IP literal if provided directly
    is_ip_literal = False
    try:
        ipaddress.ip_address(hostname)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False

    if is_ip_literal:
        if is_ip_blocked(hostname):
            raise URLValidationError(
                f"Access to private/reserved IP address is forbidden: {hostname}",
                "BLOCKED_URL",
            )
    else:
        # Require at least one dot for public DNS hostnames
        if "." not in hostname:
            raise URLValidationError("Invalid public hostname", "INVALID_URL")

    try:
        port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise URLValidationError("Invalid port number", "INVALID_URL") from exc

    if port < 1 or port > 65535:
        raise URLValidationError("Port out of valid range", "INVALID_URL")

    # Optional allowlist check
    if not _host_matches_allowlist(hostname, allowed_domains):
        raise URLValidationError(
            f"Domain is not in allowlist: {hostname}",
            "DOMAIN_NOT_ALLOWED",
        )

    # Normalize URL (strip fragment, lowercase scheme/host)
    netloc = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 443 if scheme == "https" else 80
    if port != default_port:
        netloc = f"{netloc}:{port}"

    normalized = urlunsplit((scheme, netloc, parsed.path or "/", parsed.query, ""))
    resolved_ips = (hostname,) if is_ip_literal else ()
    return ValidatedURL(
        original_url=url,
        normalized_url=normalized,
        scheme=scheme,
        hostname=hostname,
        port=port,
        resolved_ips=resolved_ips,
    )


async def resolve_and_validate_url(
    raw_url: str,
    allowed_domains: Iterable[str] = (),
    dns_timeout: float = 5.0,
) -> ValidatedURL:
    """Validate URL syntax AND resolve DNS to reject private/reserved targets (SSRF/rebinding)."""
    base = validate_url_syntax(raw_url, allowed_domains=allowed_domains)
    if base.resolved_ips:
        return base

    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(
                base.hostname,
                base.port,
                family=socket.AF_UNSPEC,
                type=socket.SOCK_STREAM,
            ),
            timeout=dns_timeout,
        )
    except TimeoutError as exc:
        raise URLValidationError(
            f"DNS resolution timed out for {base.hostname}",
            "DOWNLOAD_FAILED",
        ) from exc
    except OSError as exc:
        raise URLValidationError(
            f"Unable to resolve hostname {base.hostname}: {exc}",
            "DOWNLOAD_FAILED",
        ) from exc

    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if is_ip_blocked(ip_str):
            raise URLValidationError(
                f"Hostname {base.hostname} resolved to blocked IP {ip_str}",
                "BLOCKED_URL",
            )
        if ip_str not in ips:
            ips.append(ip_str)

    if not ips:
        raise URLValidationError(
            f"Hostname {base.hostname} did not resolve to any IP address",
            "DOWNLOAD_FAILED",
        )

    return ValidatedURL(
        original_url=base.original_url,
        normalized_url=base.normalized_url,
        scheme=base.scheme,
        hostname=base.hostname,
        port=base.port,
        resolved_ips=tuple(ips),
    )
