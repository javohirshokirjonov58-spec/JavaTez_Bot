"""Direct HTTP/HTTPS permitted video media adapter with full SSRF/DNS protection."""

from __future__ import annotations

import asyncio
import logging
import posixpath
from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from app.platforms.base import (
    BasePlatformAdapter,
    MediaDownloadResult,
    MediaMetadata,
    PlatformError,
    ProgressCallback,
)
from app.security.file_validator import (
    SUPPORTED_CONTENT_TYPES,
    SUPPORTED_VIDEO_EXTENSIONS,
    FileValidationError,
    sanitize_filename,
    validate_video_file,
)
from app.security.url_validator import (
    URLValidationError,
    ValidatedURL,
    resolve_and_validate_url,
    validate_url_syntax,
)

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 64 * 1024  # 64 KB streaming chunks — avoids loading large videos into RAM
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})


def has_supported_video_extension(url: str) -> bool:
    """Return True if URL path ends with a supported video file extension."""
    path = urlsplit(url).path.lower()
    ext = posixpath.splitext(path)[1]
    return ext in SUPPORTED_VIDEO_EXTENSIONS


class DirectMediaAdapter(BasePlatformAdapter):
    """Fully implemented adapter for direct, publicly accessible video URLs.

    Security measures:
    - Validates scheme, host, credentials, allowlist, and DNS resolution (SSRF protection).
    - Re-validates every HTTP redirect hop against private/reserved IP ranges.
    - Enforces both Content-Length and actual streamed byte limits.
    - Validates downloaded file signature (magic bytes).
    - Never follows authentication walls or bypasses access controls.
    """

    name: ClassVar[str] = "direct_media"
    display_name: ClassVar[str] = "Direct Media (MP4/MOV/MKV/WEBM/AVI)"
    domains: ClassVar[tuple[str, ...]] = ()
    is_download_supported: ClassVar[bool] = True

    def __init__(
        self,
        *,
        allowed_domains: Iterable[str] = (),
        http_timeout: float = 30.0,
        max_redirects: int = 5,
        http_client: httpx.AsyncClient | None = None,
        resolve_dns: bool = True,
    ) -> None:
        self.allowed_domains = tuple(allowed_domains)
        self.http_timeout = http_timeout
        self.max_redirects = max_redirects
        self._resolve_dns = resolve_dns
        self._external_client = http_client is not None
        self._client = http_client

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(
                connect=min(10.0, self.http_timeout),
                read=self.http_timeout,
                write=self.http_timeout,
                pool=10.0,
            )
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
            self._client = httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                follow_redirects=False,  # Manually re-validate every redirect hop!
                headers={
                    "User-Agent": "JavaTezBot/1.0 (+https://github.com/javohirshokirjonov58-spec/JavaTez_Bot)"
                },
            )
        return self._client

    def matches_url(self, url: str) -> bool:
        return has_supported_video_extension(url)

    async def _validate_hop(self, url: str) -> ValidatedURL:
        try:
            if self._resolve_dns:
                return await resolve_and_validate_url(url, allowed_domains=self.allowed_domains)
            return validate_url_syntax(url, allowed_domains=self.allowed_domains)
        except URLValidationError as exc:
            raise PlatformError(str(exc), error_code=exc.error_code) from exc

    async def validate_url(self, url: str) -> bool:
        await self._validate_hop(url)
        return True

    async def _follow_redirects_safely(
        self,
        url: str,
        method: str = "HEAD",
    ) -> tuple[str, httpx.Response]:
        """Execute request while manually validating every redirect hop for SSRF safety."""
        client = self._get_client()
        current_url = url
        for _hop in range(self.max_redirects + 1):
            validated = await self._validate_hop(current_url)
            try:
                response = await client.request(method, validated.normalized_url)
            except httpx.TimeoutException as exc:
                raise PlatformError("Request timed out", error_code="TIMEOUT") from exc
            except httpx.HTTPError as exc:
                raise PlatformError(f"HTTP request failed: {exc}", error_code="DOWNLOAD_FAILED") from exc

            if response.status_code in _REDIRECT_STATUS_CODES:
                location = response.headers.get("location")
                await response.aclose()
                if not location:
                    raise PlatformError("Redirect response missing Location header", "DOWNLOAD_FAILED")
                current_url = urljoin(validated.normalized_url, location)
                continue

            return validated.normalized_url, response

        raise PlatformError("Too many redirects", error_code="DOWNLOAD_FAILED")

    def _check_content_type(self, content_type: str | None, url: str) -> str:
        base_type = (content_type or "").split(";", 1)[0].strip().lower()
        if base_type in SUPPORTED_CONTENT_TYPES:
            return base_type
        if base_type.startswith("video/"):
            return base_type
        # Allow empty content-type only when URL explicitly has a video extension
        if not base_type and has_supported_video_extension(url):
            return "application/octet-stream"
        raise PlatformError(
            f"Unsupported content type: {base_type or 'unknown'}",
            error_code="INVALID_MEDIA",
        )

    def _infer_filename(self, url: str, content_disposition: str | None, content_type: str) -> str:
        if content_disposition and "filename=" in content_disposition:
            raw_name = content_disposition.split("filename=", 1)[1].strip().strip('"').strip("'")
            if raw_name:
                ext = posixpath.splitext(raw_name)[1].lower()
                if ext in SUPPORTED_VIDEO_EXTENSIONS:
                    return sanitize_filename(raw_name, default_ext=ext)

        path_name = unquote(posixpath.basename(urlsplit(url).path))
        ext = posixpath.splitext(path_name)[1].lower()
        if ext in SUPPORTED_VIDEO_EXTENSIONS:
            return sanitize_filename(path_name, default_ext=ext)

        type_to_ext = {
            "video/mp4": ".mp4",
            "video/quicktime": ".mov",
            "video/x-matroska": ".mkv",
            "video/webm": ".webm",
            "video/x-msvideo": ".avi",
            "video/avi": ".avi",
        }
        return sanitize_filename(
            path_name or "javatez_video", default_ext=type_to_ext.get(content_type, ".mp4")
        )

    async def get_metadata(self, url: str) -> MediaMetadata:
        final_url, response = await self._follow_redirects_safely(url, method="HEAD")
        try:
            # Some servers reject HEAD with 403/405; do not bypass auth (keep 401/403 as error)
            if response.status_code == 405:
                await response.aclose()
                final_url, response = await self._follow_redirects_safely(final_url, method="GET")

            if response.status_code in (401, 403):
                raise PlatformError("Access denied by remote server", error_code="DOWNLOAD_FAILED")
            if response.status_code >= 400:
                raise PlatformError(
                    f"Remote server returned HTTP {response.status_code}",
                    error_code="DOWNLOAD_FAILED",
                )

            content_type = self._check_content_type(response.headers.get("content-type"), final_url)
            content_length_raw = response.headers.get("content-length")
            file_size = (
                int(content_length_raw) if content_length_raw and content_length_raw.isdigit() else None
            )
            filename = self._infer_filename(
                final_url,
                response.headers.get("content-disposition"),
                content_type,
            )
            title = posixpath.splitext(filename)[0].replace("_", " ").strip() or "JavaTez Video"
            return MediaMetadata(
                platform=self.name,
                url=final_url,
                title=title,
                file_size=file_size,
                content_type=content_type,
                filename=filename,
            )
        finally:
            await response.aclose()

    async def get_media(
        self,
        url: str,
        destination_dir: Path,
        max_file_size: int,
        progress_callback: ProgressCallback | None = None,
    ) -> MediaDownloadResult:
        await asyncio.to_thread(destination_dir.mkdir, parents=True, exist_ok=True)
        client = self._get_client()
        current_url = url
        stream_ctx = None

        for _hop in range(self.max_redirects + 1):
            validated = await self._validate_hop(current_url)
            try:
                stream_ctx = client.stream("GET", validated.normalized_url)
                response = await stream_ctx.__aenter__()
            except httpx.TimeoutException as exc:
                raise PlatformError("Download request timed out", error_code="TIMEOUT") from exc
            except httpx.HTTPError as exc:
                raise PlatformError(f"Download failed: {exc}", error_code="DOWNLOAD_FAILED") from exc

            if response.status_code in _REDIRECT_STATUS_CODES:
                location = response.headers.get("location")
                await stream_ctx.__aexit__(None, None, None)
                stream_ctx = None
                if not location:
                    raise PlatformError("Redirect response missing Location header", "DOWNLOAD_FAILED")
                current_url = urljoin(validated.normalized_url, location)
                continue

            current_url = validated.normalized_url
            break
        else:
            raise PlatformError("Too many redirects", error_code="DOWNLOAD_FAILED")

        assert stream_ctx is not None
        part_path: Path | None = None
        try:
            if response.status_code in (401, 403):
                raise PlatformError("Access denied by remote server", error_code="DOWNLOAD_FAILED")
            if response.status_code >= 400:
                raise PlatformError(
                    f"Remote server returned HTTP {response.status_code}",
                    error_code="DOWNLOAD_FAILED",
                )

            content_type = self._check_content_type(response.headers.get("content-type"), current_url)
            content_length_raw = response.headers.get("content-length")
            expected_size = (
                int(content_length_raw) if content_length_raw and content_length_raw.isdigit() else None
            )
            if expected_size is not None and expected_size > max_file_size:
                raise PlatformError(
                    f"File size {expected_size} exceeds limit {max_file_size}",
                    error_code="FILE_TOO_LARGE",
                )

            filename = self._infer_filename(
                current_url,
                response.headers.get("content-disposition"),
                content_type,
            )
            final_path = destination_dir / filename
            part_path = destination_dir / f"{filename}.part"

            downloaded = 0
            last_reported_pct = -1
            with part_path.open("wb") as handle:
                async for chunk in response.aiter_bytes(chunk_size=_CHUNK_SIZE):
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > max_file_size:
                        raise PlatformError(
                            f"Downloaded size exceeded limit {max_file_size}",
                            error_code="FILE_TOO_LARGE",
                        )
                    handle.write(chunk)

                    if progress_callback and expected_size and expected_size > 0:
                        pct = min(99, int((downloaded / expected_size) * 100))
                        if pct >= last_reported_pct + 10:
                            last_reported_pct = pct
                            await progress_callback(pct, "Video yuklab olinmoqda...")

            if downloaded == 0:
                raise PlatformError("Downloaded file is empty", error_code="INVALID_MEDIA")

            try:
                container = validate_video_file(part_path, max_file_size=max_file_size)
            except FileValidationError as exc:
                raise PlatformError(str(exc), error_code=exc.error_code) from exc

            # Rename atomically after signature check succeeds
            part_path.replace(final_path)
            part_path = None

            if progress_callback:
                await progress_callback(100, "Yuklab olish yakunlandi.")

            metadata = MediaMetadata(
                platform=self.name,
                url=current_url,
                title=posixpath.splitext(filename)[0].replace("_", " ").strip() or "JavaTez Video",
                file_size=downloaded,
                content_type=content_type,
                filename=filename,
            )
            return MediaDownloadResult(
                file_path=final_path,
                metadata=metadata,
                bytes_downloaded=downloaded,
                container=container,
            )
        except httpx.TimeoutException as exc:
            raise PlatformError("Download timed out", error_code="TIMEOUT") from exc
        except httpx.HTTPError as exc:
            raise PlatformError(f"Stream interrupted: {exc}", error_code="DOWNLOAD_FAILED") from exc
        finally:
            if part_path is not None and part_path.exists():
                part_path.unlink(missing_ok=True)
            await stream_ctx.__aexit__(None, None, None)

    async def cleanup(self) -> None:
        if self._client is not None and not self._external_client:
            await self._client.aclose()
            self._client = None
