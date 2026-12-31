"""Integration tests for SQLAlchemy async repositories."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.database.models import JobStatus
from app.database.repositories import JobRepository, SystemLogRepository, UserRepository
from app.database.session import DatabaseManager


async def test_user_and_job_repositories(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session:
        user_repo = UserRepository(session)
        job_repo = JobRepository(session)
        log_repo = SystemLogRepository(session)

        user = await user_repo.upsert(telegram_id=101, username="javohir", first_name="Javohir")
        await user_repo.upsert(telegram_id=101, username="javohir_new", first_name="Javohir")
        assert await user_repo.count_total() == 1
        assert await user_repo.count_today() == 1

        job = await job_repo.create(
            job_id="job-1",
            user_id=user.id,
            telegram_chat_id=101,
            source_platform="direct_media",
            source_url="https://example.com/a.mp4",
            status=JobStatus.QUEUED.value,
            idempotency_key="idem-1",
        )
        await job_repo.update_status(
            job.id,
            JobStatus.PROCESSING.value,
            mark_started=True,
            progress_percent=20,
        )
        await job_repo.update_status(
            job.id,
            JobStatus.COMPLETED.value,
            file_size=2048,
            duration=12.0,
            progress_percent=100,
            mark_completed=True,
        )
        await log_repo.add("TEST", "INFO", "token=123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890")
        await session.commit()

    async with db_manager.session_factory() as session:
        stats = await JobRepository(session).get_statistics()
        assert stats["total"] == 1
        assert stats["completed"] == 1
        assert stats["failed"] == 0
        logs = await SystemLogRepository(session).list_recent(limit=5)
        assert len(logs) == 1
        assert "[REDACTED_BOT_TOKEN]" in logs[0].message


async def test_mark_stale_jobs_failed(db_manager: DatabaseManager) -> None:
    async with db_manager.session_factory() as session:
        user = await UserRepository(session).upsert(telegram_id=202, username="u", first_name="U")
        job = await JobRepository(session).create(
            job_id="job-stale",
            user_id=user.id,
            telegram_chat_id=202,
            source_platform="direct_media",
            source_url="https://example.com/b.mp4",
            status=JobStatus.PROCESSING.value,
        )
        job.started_at = datetime.now(UTC) - timedelta(hours=2)
        await session.commit()

    async with db_manager.session_factory() as session:
        changed = await JobRepository(session).mark_stale_failed(older_than_seconds=600)
        await session.commit()
        assert changed == 1
        updated = await JobRepository(session).get_by_id("job-stale")
        assert updated is not None
        assert updated.status == JobStatus.FAILED.value
        assert updated.error_code == "TIMEOUT"
