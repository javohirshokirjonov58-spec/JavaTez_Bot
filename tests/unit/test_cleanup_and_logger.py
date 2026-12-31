"""Unit tests for secret redaction, cleanup safety, and rate limiter."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from app.security.rate_limiter import RateLimiter
from app.utils.cleanup import cleanup_expired_files, create_job_dir, remove_path_safely, safe_resolve_within
from app.utils.logger import redact_secrets


def test_secret_redaction() -> None:
    sample = (
        "token=1234567890:AAFakeDummyTokenForUnitTestOnly1234567 "
        "db=postgresql+asyncpg://javatez:supersecret@localhost:5432/db "
        "api_key=MY_SECRET_KEY_12345"
    )
    redacted = redact_secrets(sample)
    assert "AAFakeDummyTokenForUnitTestOnly1234567" not in redacted
    assert "supersecret" not in redacted
    assert "MY_SECRET_KEY_12345" not in redacted
    assert "[REDACTED" in redacted


def test_cleanup_prevents_path_traversal(tmp_path: Path) -> None:
    storage = tmp_path / "storage"
    storage.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me", encoding="utf-8")

    with pytest.raises(ValueError):
        safe_resolve_within(storage, outside)
    assert remove_path_safely(storage, outside) is False
    assert outside.exists()


def test_cleanup_expired_files(tmp_path: Path) -> None:
    storage = tmp_path / "storage"
    job_dir = create_job_dir(storage, "job-123")
    old_file = job_dir / "old.mp4"
    old_file.write_bytes(b"old")
    old_ts = time.time() - 7200
    os.utime(old_file, (old_ts, old_ts))
    os.utime(job_dir, (old_ts, old_ts))

    fresh_dir = create_job_dir(storage, "job-fresh")
    fresh_file = fresh_dir / "new.mp4"
    fresh_file.write_bytes(b"new")

    removed = cleanup_expired_files(storage, ttl_seconds=3600)
    assert removed >= 1
    assert not old_file.exists()
    assert fresh_file.exists()


async def test_rate_limiter_redis_and_fallback(fake_redis) -> None:
    rl = RateLimiter(max_requests=3, window_seconds=60, redis_client=fake_redis)
    for _ in range(3):
        allowed, _ = await rl.is_allowed(42)
        assert allowed is True
    allowed, retry = await rl.is_allowed(42)
    assert allowed is False
    assert retry >= 1.0

    local_rl = RateLimiter(max_requests=2, window_seconds=60, redis_client=None)
    assert (await local_rl.is_allowed(7))[0] is True
    assert (await local_rl.is_allowed(7))[0] is True
    assert (await local_rl.is_allowed(7))[0] is False
