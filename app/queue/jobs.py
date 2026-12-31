"""Redis-backed asynchronous priority job queue with idempotency, retries, and crash recovery."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import asdict, dataclass
from typing import Any

logger = logging.getLogger(__name__)

PENDING_KEY = "jt:queue:pending"
PROCESSING_KEY = "jt:queue:processing"
MAINTENANCE_KEY = "jt:maintenance"


def build_idempotency_key(telegram_user_id: int, normalized_url: str) -> str:
    """Generate deterministic idempotency key for a user + normalized URL."""
    digest = hashlib.sha256(f"{telegram_user_id}:{normalized_url}".encode()).hexdigest()[:32]
    return f"{telegram_user_id}:{digest}"


@dataclass(slots=True)
class QueuedJob:
    """Payload stored in Redis for each queued video processing task."""

    job_id: str
    user_db_id: int
    telegram_user_id: int
    chat_id: int
    url: str
    platform: str
    status_message_id: int | None = None
    reply_to_message_id: int | None = None
    priority: int = 5  # Lower number = higher priority (1..10)
    retries: int = 0
    max_retries: int = 2
    created_at: float = 0.0
    idempotency_key: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> QueuedJob:
        data = json.loads(raw)
        return cls(**data)


class RedisJobQueue:
    """Async Redis priority queue supporting idempotency, cancellation, heartbeat, and recovery."""

    def __init__(
        self,
        redis_client: Any,
        visibility_timeout: int = 600,
        state_ttl: int = 86400,
        idempotency_ttl: int = 300,
        delivery_lock_ttl: int = 86400,
    ) -> None:
        self.redis = redis_client
        self.visibility_timeout = visibility_timeout
        self.state_ttl = state_ttl
        self.idempotency_ttl = idempotency_ttl
        self.delivery_lock_ttl = delivery_lock_ttl

    @staticmethod
    def _job_key(job_id: str) -> str:
        return f"jt:job:{job_id}"

    @staticmethod
    def _payload_key(job_id: str) -> str:
        return f"jt:job:{job_id}:payload"

    @staticmethod
    def _idem_key(idem_key: str) -> str:
        return f"jt:idem:{idem_key}"

    @staticmethod
    def _user_jobs_key(telegram_user_id: int) -> str:
        return f"jt:user_jobs:{telegram_user_id}"

    @staticmethod
    def _cancel_key(job_id: str) -> str:
        return f"jt:cancel:{job_id}"

    @staticmethod
    def _delivery_lock_key(job_id: str) -> str:
        return f"jt:delivered:{job_id}"

    @staticmethod
    def _worker_hb_key(worker_id: str) -> str:
        return f"jt:worker:{worker_id}:hb"

    def _compute_score(self, priority: int, ts: float | None = None) -> float:
        """Combine priority (1-10) and timestamp into a monotonically sortable score."""
        now = ts if ts is not None else time.time()
        clamped = max(1, min(10, int(priority)))
        return clamped * 1_000_000_000_000.0 + now

    async def enqueue(self, job: QueuedJob) -> tuple[bool, str | None]:
        """Enqueue a job atomically with idempotency protection.

        Returns (enqueued, existing_job_id_if_duplicate).
        """
        if not job.created_at:
            job.created_at = time.time()

        if job.idempotency_key:
            acquired = await self.redis.set(
                self._idem_key(job.idempotency_key),
                job.job_id,
                nx=True,
                ex=self.idempotency_ttl,
            )
            if not acquired:
                existing = await self.redis.get(self._idem_key(job.idempotency_key))
                return False, str(existing) if existing else None

        score = self._compute_score(job.priority, job.created_at)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(self._payload_key(job.job_id), job.to_json(), ex=self.state_ttl)
            pipe.hset(
                self._job_key(job.job_id),
                mapping={
                    "status": "QUEUED",
                    "progress": "0",
                    "detail": "Navbatda kutilmoqda",
                    "platform": job.platform,
                    "retries": str(job.retries),
                    "updated_at": str(time.time()),
                },
            )
            pipe.expire(self._job_key(job.job_id), self.state_ttl)
            pipe.sadd(self._user_jobs_key(job.telegram_user_id), job.job_id)
            pipe.expire(self._user_jobs_key(job.telegram_user_id), self.state_ttl)
            pipe.zadd(PENDING_KEY, {job.job_id: score})
            await pipe.execute()

        return True, job.job_id

    async def dequeue(self, worker_id: str) -> QueuedJob | None:
        """Pop the highest-priority pending job and move it to the processing set."""
        items = await self.redis.zpopmin(PENDING_KEY, count=1)
        if not items:
            return None

        job_id = str(items[0][0])
        if await self.is_cancelled(job_id):
            await self.mark_terminal(job_id, "CANCELLED", detail="Bekor qilindi")
            return None

        raw_payload = await self.redis.get(self._payload_key(job_id))
        if not raw_payload:
            logger.warning("Missing payload for popped job %s", job_id)
            return None

        job = QueuedJob.from_json(raw_payload)
        deadline = time.time() + self.visibility_timeout
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zadd(PROCESSING_KEY, {job_id: deadline})
            pipe.hset(
                self._job_key(job_id),
                mapping={
                    "status": "PROCESSING",
                    "worker_id": worker_id,
                    "updated_at": str(time.time()),
                },
            )
            pipe.expire(self._job_key(job_id), self.state_ttl)
            await pipe.execute()
        return job

    async def update_state(
        self,
        job_id: str,
        status: str,
        progress: int | None = None,
        detail: str | None = None,
    ) -> None:
        mapping: dict[str, str] = {
            "status": status,
            "updated_at": str(time.time()),
        }
        if progress is not None:
            mapping["progress"] = str(max(0, min(100, int(progress))))
        if detail is not None:
            mapping["detail"] = detail[:300]
        await self.redis.hset(self._job_key(job_id), mapping=mapping)
        await self.redis.expire(self._job_key(job_id), self.state_ttl)

    async def extend_lease(self, job_id: str) -> None:
        """Refresh visibility timeout while worker is actively processing the job."""
        await self.redis.zadd(PROCESSING_KEY, {job_id: time.time() + self.visibility_timeout})

    async def get_state(self, job_id: str) -> dict[str, str]:
        return dict(await self.redis.hgetall(self._job_key(job_id)))

    async def mark_terminal(
        self,
        job_id: str,
        status: str,
        telegram_user_id: int | None = None,
        detail: str | None = None,
    ) -> None:
        """Remove job from processing/pending sets and clear user active slot."""
        if telegram_user_id is None:
            raw = await self.redis.get(self._payload_key(job_id))
            if raw:
                try:
                    telegram_user_id = QueuedJob.from_json(raw).telegram_user_id
                except Exception:
                    telegram_user_id = None

        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zrem(PENDING_KEY, job_id)
            pipe.zrem(PROCESSING_KEY, job_id)
            mapping = {
                "status": status,
                "progress": "100" if status == "COMPLETED" else "0",
                "updated_at": str(time.time()),
            }
            if detail:
                mapping["detail"] = detail[:300]
            pipe.hset(self._job_key(job_id), mapping=mapping)
            pipe.expire(self._job_key(job_id), self.state_ttl)
            if telegram_user_id is not None:
                pipe.srem(self._user_jobs_key(telegram_user_id), job_id)
            await pipe.execute()

    async def requeue_for_retry(self, job: QueuedJob) -> bool:
        """Re-enqueue a failed job with bounded retries and slight backoff delay."""
        if job.retries >= job.max_retries:
            return False
        job.retries += 1
        retry_ts = time.time() + (2.0**job.retries)
        score = self._compute_score(min(10, job.priority + 1), retry_ts)
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.zrem(PROCESSING_KEY, job.job_id)
            pipe.set(self._payload_key(job.job_id), job.to_json(), ex=self.state_ttl)
            pipe.hset(
                self._job_key(job.job_id),
                mapping={
                    "status": "QUEUED",
                    "retries": str(job.retries),
                    "detail": f"Qayta urinish ({job.retries}/{job.max_retries})...",
                    "updated_at": str(time.time()),
                },
            )
            pipe.zadd(PENDING_KEY, {job.job_id: score})
            await pipe.execute()
        return True

    async def request_cancel(self, job_id: str, telegram_user_id: int) -> bool:
        """Flag a job as cancelled and remove it from the pending queue if not yet started."""
        raw = await self.redis.get(self._payload_key(job_id))
        if raw:
            job = QueuedJob.from_json(raw)
            if job.telegram_user_id != telegram_user_id:
                return False

        await self.redis.set(self._cancel_key(job_id), "1", ex=self.state_ttl)
        removed = await self.redis.zrem(PENDING_KEY, job_id)
        if removed:
            await self.mark_terminal(
                job_id, "CANCELLED", telegram_user_id=telegram_user_id, detail="Bekor qilindi"
            )
        else:
            await self.update_state(job_id, "CANCELLED", detail="Bekor qilish so'raldi...")
        return True

    async def is_cancelled(self, job_id: str) -> bool:
        return bool(await self.redis.exists(self._cancel_key(job_id)))

    async def acquire_delivery_lock(self, job_id: str) -> bool:
        """Prevent duplicate Telegram deliveries of the same job."""
        return bool(
            await self.redis.set(self._delivery_lock_key(job_id), "1", nx=True, ex=self.delivery_lock_ttl)
        )

    async def get_user_active_jobs(self, telegram_user_id: int) -> list[str]:
        return sorted(await self.redis.smembers(self._user_jobs_key(telegram_user_id)))

    async def release_user_job(self, telegram_user_id: int, job_id: str) -> None:
        await self.redis.srem(self._user_jobs_key(telegram_user_id), job_id)

    async def release_idempotency_key(self, idem_key: str) -> None:
        if idem_key:
            await self.redis.delete(self._idem_key(idem_key))

    async def recover_stale_jobs(self) -> int:
        """Move jobs whose processing lease expired back to pending (or mark failed if retries exhausted)."""
        now = time.time()
        expired_ids = await self.redis.zrangebyscore(PROCESSING_KEY, 0, now)
        recovered = 0
        for raw_id in expired_ids:
            job_id = str(raw_id)
            raw_payload = await self.redis.get(self._payload_key(job_id))
            if not raw_payload:
                await self.redis.zrem(PROCESSING_KEY, job_id)
                continue
            job = QueuedJob.from_json(raw_payload)
            if await self.is_cancelled(job_id):
                await self.mark_terminal(job_id, "CANCELLED", telegram_user_id=job.telegram_user_id)
                continue
            if await self.requeue_for_retry(job):
                recovered += 1
                logger.warning("Recovered stale job %s (retry %d/%d)", job_id, job.retries, job.max_retries)
            else:
                await self.mark_terminal(
                    job_id,
                    "FAILED",
                    telegram_user_id=job.telegram_user_id,
                    detail="Worker javob bermadi (maksimal urinishlar tugadi)",
                )
        return recovered

    async def queue_lengths(self) -> dict[str, int]:
        pending = int(await self.redis.zcard(PENDING_KEY))
        processing = int(await self.redis.zcard(PROCESSING_KEY))
        return {"pending": pending, "processing": processing, "total": pending + processing}

    async def send_heartbeat(self, worker_id: str, ttl: int = 35, active_tasks: int = 0) -> None:
        payload = json.dumps({"worker_id": worker_id, "active_tasks": active_tasks, "ts": time.time()})
        await self.redis.set(self._worker_hb_key(worker_id), payload, ex=ttl)

    async def active_workers(self) -> list[dict[str, Any]]:
        workers: list[dict[str, Any]] = []
        async for key in self.redis.scan_iter(match="jt:worker:*:hb"):
            raw = await self.redis.get(key)
            if raw:
                try:
                    workers.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
        return workers

    async def set_maintenance(self, enabled: bool) -> None:
        await self.redis.set(MAINTENANCE_KEY, "1" if enabled else "0")

    async def is_maintenance(self) -> bool:
        val = await self.redis.get(MAINTENANCE_KEY)
        return val == "1"
