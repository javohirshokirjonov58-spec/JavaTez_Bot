"""Unit tests for file signature validation and filename sanitization."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.security.file_validator import (
    FileValidationError,
    detect_container_from_magic,
    sanitize_filename,
    validate_video_file,
)
from tests.conftest import make_avi_bytes, make_mkv_bytes, make_mp4_bytes, make_webm_bytes


def test_detect_magic_bytes() -> None:
    assert detect_container_from_magic(make_mp4_bytes()) == "mp4"
    assert detect_container_from_magic(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00") == "mov"
    assert detect_container_from_magic(make_mkv_bytes()) == "mkv"
    assert detect_container_from_magic(make_webm_bytes()) == "webm"
    assert detect_container_from_magic(make_avi_bytes()) == "avi"
    assert detect_container_from_magic(b"<html>not a video</html>") is None
    assert detect_container_from_magic(b"short") is None


def test_validate_video_file_checks(tmp_path: Path) -> None:
    mp4_file = tmp_path / "sample.mp4"
    mp4_file.write_bytes(make_mp4_bytes(100))
    assert validate_video_file(mp4_file, max_file_size=1024) == "mp4"

    with pytest.raises(FileValidationError) as exc:
        validate_video_file(mp4_file, max_file_size=10)
    assert exc.value.error_code == "FILE_TOO_LARGE"

    spoofed = tmp_path / "fake.mp4"
    spoofed.write_bytes(b"#!/bin/bash\necho hacked\n")
    with pytest.raises(FileValidationError) as exc:
        validate_video_file(spoofed)
    assert exc.value.error_code == "INVALID_MEDIA"

    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(FileValidationError):
        validate_video_file(empty)


def test_sanitize_filename() -> None:
    assert sanitize_filename("../../etc/passwd.mp4") == "etc_passwd.mp4"
    assert sanitize_filename("my video! (HD)", default_ext=".mp4") == "my_video_HD.mp4"
    assert sanitize_filename("   ", default_ext=".mp4") == "javatez_video.mp4"
