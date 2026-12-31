"""Repository classes with parameterized SQLAlchemy 2 queries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import TERMINAL_STATUSES, Job, JobStatus, SystemLog, User, utcnow
from app.utils.logger import redact_secrets


class UserRepository:
    """Data access layer for Telegram users."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        stmt = select(User).where(User.telegram_id == telegram_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def upsert(
        self,
        telegram_id: int,
        username: str | None = None,
        first_name: str | None = None,
    ) -> User:
        user = await self.get_by_telegram_id(telegram_id)
        now = utcnow()
        if user is None:
            user = User(
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
                created_at=now,
                last_active=now,
            )
            self.session.add(user)
        else:
            user.username = username
            user.first_name = first_name
            user.last_active = now
        await self.session.flush()
        return user

    async def list_recent(self, limit: int = 20) -> list[User]:
        stmt = select(User).order_by(User.last_active.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_all_telegram_ids(self) -> list[int]:
        stmt = select(User.telegram_id).order_by(User.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def count_total(self) -> int:
        stmt = select(func.count(User.id))
        return int((await self.session.execute(stmt)).scalar_one())

    async def count_today(self) -> int:
        start_of_day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        stmt = select(func.count(User.id)).where(User.created_at >= start_of_day)
        return int((await self.session.execute(stmt)).scalar_one())


class JobRepository:
    """Data access layer for video processing jobs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        job_id: str,
        user_id: int,
        telegram_chat_id: int,
        source_platform: str,
        source_url: str,
        status: str = JobStatus.RECEIVED.value,
        idempotency_key: str | None = None,
        status_message_id: int | None = None,
    ) -> Job:
        job = Job(
            id=job_id,
            user_id=user_id,
            telegram_chat_id=telegram_chat_id,
            source_platform=source_platform,
            source_url=source_url,
            status=status,
            idempotency_key=idempotency_key,
            status_message_id=status_message_id,
            created_at=utcnow(),
        )
        self.session.add(job)
        await self.session.flush()
        return job

    async def get_by_id(self, job_id: str) -> Job | None:
        stmt = select(Job).where(Job.id == job_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_idempotency_key(self, key: str) -> Job | None:
        stmt = select(Job).where(Job.idempotency_key == key)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_user(self, user_id: int) -> list[Job]:
        stmt = (
            select(Job)
            .where(Job.user_id == user_id, Job.status.not_in(TERMINAL_STATUSES))
            .order_by(Job.created_at.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def update_status(
        self,
        job_id: str,
        status: str,
        *,
        progress_percent: int | None = None,
        file_size: int | None = None,
        duration: float | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        status_message_id: int | None = None,
        retry_count: int | None = None,
        mark_started: bool = False,
        mark_completed: bool = False,
    ) -> None:
        values: dict[str, Any] = {"status": status}
        if progress_percent is not None:
            values["progress_percent"] = max(0, min(100, int(progress_percent)))
        if file_size is not None:
            values["file_size"] = file_size
        if duration is not None:
            values["duration"] = duration
        if error_code is not None:
            values["error_code"] = error_code
        if error_message is not None:
            values["error_message"] = redact_secrets(error_message)[:1000]
        if status_message_id is not None:
            values["status_message_id"] = status_message_id
        if retry_count is not None:
            values["retry_count"] = retry_count
        if mark_started:
            values["started_at"] = utcnow()
        if mark_completed or status in TERMINAL_STATUSES:
            values["completed_at"] = utcnow()
        stmt = update(Job).where(Job.id == job_id).values(**values)
        await self.session.execute(stmt)

    async def list_recent(self, limit: int = 20) -> list[Job]:
        stmt = select(Job).order_by(Job.created_at.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_errors(self, limit: int = 20) -> list[Job]:
        stmt = (
            select(Job)
            .where(Job.status == JobStatus.FAILED.value)
            .order_by(Job.created_at.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_statistics(self) -> dict[str, Any]:
        total = int((await self.session.execute(select(func.count(Job.id)))).scalar_one())
        completed = int(
            (
                await self.session.execute(
                    select(func.count(Job.id)).where(Job.status == JobStatus.COMPLETED.value)
                )
            ).scalar_one()
        )
        failed = int(
            (
                await self.session.execute(
                    select(func.count(Job.id)).where(Job.status == JobStatus.FAILED.value)
                )
            ).scalar_one()
        )
        cancelled = int(
            (
                await self.session.execute(
                    select(func.count(Job.id)).where(Job.status == JobStatus.CANCELLED.value)
                )
            ).scalar_one()
        )
        active = int(
            (
                await self.session.execute(
                    select(func.count(Job.id)).where(Job.status.not_in(TERMINAL_STATUSES))
                )
            ).scalar_one()
        )

        # Compute average duration in Python for cross-DB compatibility (PostgreSQL & SQLite)
        stmt = (
            select(Job.started_at, Job.completed_at)
            .where(
                Job.status == JobStatus.COMPLETED.value,
                Job.started_at.is_not(None),
                Job.completed_at.is_not(None),
            )
            .order_by(Job.completed_at.desc())
            .limit(500)
        )
        rows = (await self.session.execute(stmt)).all()
        durations: list[float] = []
        for started_at, completed_at in rows:
            if started_at and completed_at:
                s = started_at.replace(tzinfo=UTC) if started_at.tzinfo is None else started_at
                c = completed_at.replace(tzinfo=UTC) if completed_at.tzinfo is None else completed_at
                diff = (c - s).total_seconds()
                if diff >= 0:
                    durations.append(diff)
        avg_seconds = round(sum(durations) / len(durations), 2) if durations else 0.0

        return {
            "total": total,
            "completed": completed,
            "failed": failed,
            "cancelled": cancelled,
            "active": active,
            "avg_processing_seconds": avg_seconds,
        }

    async def mark_stale_failed(self, older_than_seconds: int) -> int:
        cutoff = utcnow() - timedelta(seconds=older_than_seconds)
        stmt = (
            update(Job)
            .where(
                Job.status.in_(
                    [
                        JobStatus.PROCESSING.value,
                        JobStatus.CONVERTING.value,
                        JobStatus.UPLOADING.value,
                    ]
                ),
                Job.started_at < cutoff,
            )
            .values(
                status=JobStatus.FAILED.value,
                error_code="TIMEOUT",
                error_message="Job exceeded maximum stale execution window",
                completed_at=utcnow(),
            )
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount or 0)


class SystemLogRepository:
    """Data access layer for structured operational logs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, event_type: str, severity: str, message: str) -> SystemLog:
        entry = SystemLog(
            event_type=event_type[:64],
            severity=severity.upper()[:16],
            message=redact_secrets(message)[:2000],
            created_at=utcnow(),
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list_recent(self, limit: int = 20, severity: str | None = None) -> list[SystemLog]:
        stmt = select(SystemLog)
        if severity:
            stmt = stmt.where(SystemLog.severity == severity.upper())
        stmt = stmt.order_by(SystemLog.created_at.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())
