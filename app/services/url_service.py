"""URL extraction and validation service."""

from __future__ import annotations

from collections.abc import Iterable

from app.security.url_validator import (
    URLValidationError,
    ValidatedURL,
    extract_first_url,
    resolve_and_validate_url,
    validate_url_syntax,
)


class URLService:
    """Facade for extracting, normalizing, and validating incoming URLs."""

    def __init__(self, allowed_domains: Iterable[str] = ()) -> None:
        self.allowed_domains = tuple(allowed_domains)

    def extract(self, text: str | None) -> str | None:
        """Extract first HTTP/HTTPS URL from text."""
        return extract_first_url(text)

    def validate_fast(self, raw_url: str) -> ValidatedURL:
        """Fast synchronous URL check for sub-500ms Telegram handler acknowledgement."""
        return validate_url_syntax(raw_url, allowed_domains=self.allowed_domains)

    async def validate_full(self, raw_url: str) -> ValidatedURL:
        """Full async validation including DNS resolution / SSRF guard."""
        return await resolve_and_validate_url(raw_url, allowed_domains=self.allowed_domains)


__all__ = ["URLService", "URLValidationError", "ValidatedURL"]
