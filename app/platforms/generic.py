"""Generic fallback adapter for permitted public HTTP/HTTPS video resources."""

from __future__ import annotations

from typing import ClassVar

from app.platforms.direct_media import DirectMediaAdapter


class GenericMediaAdapter(DirectMediaAdapter):
    """Fallback adapter that attempts strictly validated direct-media retrieval.

    Only succeeds if the remote URL returns a permitted video/* Content-Type
    and passes SSRF, DNS, size, and file-signature checks.
    """

    name: ClassVar[str] = "generic"
    display_name: ClassVar[str] = "Generic Direct Media"
    domains: ClassVar[tuple[str, ...]] = ()
    is_download_supported: ClassVar[bool] = True

    def matches_url(self, url: str) -> bool:
        return True
