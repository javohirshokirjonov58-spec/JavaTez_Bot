"""File signature (magic bytes), format, size, and filename validation."""

from __future__ import annotations

import re
from pathlib import Path

SUPPORTED_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi"})

SUPPORTED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "video/mp4",
        "video/quicktime",
        "video/x-matroska",
        "video/webm",
        "video/x-msvideo",
        "video/avi",
        "video/msvideo",
        "application/octet-stream",
    }
)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class FileValidationError(ValueError):
    """Raised when a downloaded or converted file fails validation checks."""

    def __init__(self, message: str, error_code: str = "INVALID_MEDIA") -> None:
        super().__init__(message)
        self.error_code = error_code


def detect_container_from_magic(header: bytes) -> str | None:
    """Detect real video container format from file header magic bytes.

    Returns one of: 'mp4', 'mov', 'mkv', 'webm', 'avi', or None if unrecognized.
    """
    if len(header) < 12:
        return None

    # ISO Base Media File Format (MP4 / MOV)
    if header[4:8] == b"ftyp":
        brand = header[8:12].lower()
        if brand == b"qt  ":
            return "mov"
        return "mp4"

    # EBML header (Matroska MKV / WebM)
    if header[:4] == b"\x1a\x45\xdf\xa3":
        lowered = header[:64].lower()
        if b"webm" in lowered:
            return "webm"
        return "mkv"

    # AVI (RIFF....AVI )
    if header[:4] == b"RIFF" and header[8:12] == b"AVI ":
        return "avi"

    return None


def validate_video_file(
    file_path: Path,
    max_file_size: int | None = None,
    allowed_containers: frozenset[str] | None = None,
) -> str:
    """Validate that file exists, is non-empty, respects size limit, and matches video signature.

    Returns the detected container name ('mp4', 'mov', 'mkv', 'webm', 'avi').
    """
    if not file_path.exists() or not file_path.is_file():
        raise FileValidationError(f"File does not exist: {file_path}", "INVALID_MEDIA")

    size = file_path.stat().st_size
    if size == 0:
        raise FileValidationError("File is empty", "INVALID_MEDIA")

    if max_file_size is not None and size > max_file_size:
        raise FileValidationError(
            f"File size {size} exceeds limit {max_file_size}",
            "FILE_TOO_LARGE",
        )

    with file_path.open("rb") as handle:
        header = handle.read(64)

    container = detect_container_from_magic(header)
    if container is None:
        raise FileValidationError("Unrecognized or unsupported video file signature", "INVALID_MEDIA")

    if allowed_containers is not None and container not in allowed_containers:
        raise FileValidationError(
            f"Container '{container}' is not in allowed set {sorted(allowed_containers)}",
            "INVALID_MEDIA",
        )

    return container


def sanitize_filename(name: str, default_ext: str = ".mp4", max_length: int = 80) -> str:
    """Produce a safe, readable filename suitable for Telegram uploads."""
    cleaned = _SAFE_FILENAME_RE.sub("_", name.strip()).strip("._-")
    if not cleaned:
        cleaned = "javatez_video"
    ext = default_ext if default_ext.startswith(".") else f".{default_ext}"
    stem = cleaned[: -len(ext)] if cleaned.lower().endswith(ext.lower()) else cleaned
    stem = stem[: max(1, max_length - len(ext))]
    return f"{stem}{ext}"
