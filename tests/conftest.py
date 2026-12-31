"""Shared pytest fixtures for JavaTez_Bot tests."""

from __future__ import annotations

from pathlib import Path

import fakeredis.aioredis
import pytest
from app.config.settings import Settings
from app.database.session import DatabaseManager
from app.queue.jobs import RedisJobQueue


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        bot_token="123456:TEST_TOKEN_DO_NOT_USE_IN_PRODUCTION_00000",
        admin_ids=[999001],
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        redis_url="redis://localhost:6379/15",
        storage_path=tmp_path / "storage",
        log_dir=tmp_path / "logs",
        environment="test",
        max_file_size=5 * 1024 * 1024,
        max_video_duration=600,
        max_user_jobs=2,
        worker_concurrency=2,
        job_timeout=30,
        max_job_retries=2,
        rate_limit_requests=10,
        rate_limit_window_seconds=60,
        status_update_min_interval=0.2,
    )


@pytest.fixture
async def db_manager(test_settings: Settings) -> DatabaseManager:
    mgr = DatabaseManager(test_settings.database_url)
    await mgr.create_schema()
    yield mgr
    await mgr.dispose()


@pytest.fixture
async def fake_redis():
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
def job_queue(fake_redis) -> RedisJobQueue:
    return RedisJobQueue(fake_redis, visibility_timeout=10, idempotency_ttl=60)


def make_mp4_bytes(extra_size: int = 128) -> bytes:
    """Create a minimal valid MP4 magic-byte header payload for tests."""
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + (b"\x00" * extra_size)


def make_mkv_bytes(extra_size: int = 64) -> bytes:
    return b"\x1a\x45\xdf\xa3\x01\x00\x00\x00\x00\x00\x00\x1fmatroska" + (b"\x00" * extra_size)


def make_webm_bytes(extra_size: int = 64) -> bytes:
    return b"\x1a\x45\xdf\xa3\x01\x00\x00\x00\x00\x00\x00\x1fwebm" + (b"\x00" * extra_size)


def make_avi_bytes(extra_size: int = 64) -> bytes:
    return b"RIFF\x24\x00\x00\x00AVI list" + (b"\x00" * extra_size)
