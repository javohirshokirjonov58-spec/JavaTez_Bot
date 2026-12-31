"""Integration tests for RedisJobQueue (priority, idempotency, retries, recovery, cancel)."""

from __future__ import annotations

import time

from app.queue.jobs import PROCESSING_KEY, QueuedJob, RedisJobQueue, build_idempotency_key


async def test_queue_priority_and_idempotency(job_queue: RedisJobQueue) -> None:
    low = QueuedJob(
        job_id="low",
        user_db_id=1,
        telegram_user_id=10,
        chat_id=10,
        url="https://example.com/low.mp4",
        platform="direct_media",
        priority=8,
        idempotency_key=build_idempotency_key(10, "https://example.com/low.mp4"),
    )
    high = QueuedJob(
        job_id="high",
        user_db_id=1,
        telegram_user_id=10,
        chat_id=10,
        url="https://example.com/high.mp4",
        platform="direct_media",
        priority=1,
        idempotency_key=build_idempotency_key(10, "https://example.com/high.mp4"),
    )
    dup = QueuedJob(
        job_id="low-dup",
        user_db_id=1,
        telegram_user_id=10,
        chat_id=10,
        url="https://example.com/low.mp4",
        platform="direct_media",
        priority=1,
        idempotency_key=build_idempotency_key(10, "https://example.com/low.mp4"),
    )

    assert (await job_queue.enqueue(low))[0] is True
    assert (await job_queue.enqueue(high))[0] is True
    enqueued_dup, existing = await job_queue.enqueue(dup)
    assert enqueued_dup is False
    assert existing == "low"

    first = await job_queue.dequeue("w1")
    second = await job_queue.dequeue("w1")
    assert first is not None and first.job_id == "high"
    assert second is not None and second.job_id == "low"
    assert await job_queue.dequeue("w1") is None


async def test_queue_delivery_lock_and_cancel(job_queue: RedisJobQueue) -> None:
    assert await job_queue.acquire_delivery_lock("j1") is True
    assert await job_queue.acquire_delivery_lock("j1") is False

    job = QueuedJob(
        job_id="cancel-me",
        user_db_id=1,
        telegram_user_id=55,
        chat_id=55,
        url="https://example.com/c.mp4",
        platform="direct_media",
    )
    await job_queue.enqueue(job)
    # Wrong user cannot cancel
    assert await job_queue.request_cancel("cancel-me", telegram_user_id=999) is False
    # Owner can cancel
    assert await job_queue.request_cancel("cancel-me", telegram_user_id=55) is True
    assert await job_queue.dequeue("w1") is None
    assert await job_queue.get_user_active_jobs(55) == []


async def test_queue_stale_recovery_and_heartbeat(job_queue: RedisJobQueue) -> None:
    job = QueuedJob(
        job_id="stale-1",
        user_db_id=1,
        telegram_user_id=77,
        chat_id=77,
        url="https://example.com/s.mp4",
        platform="direct_media",
        max_retries=2,
    )
    await job_queue.enqueue(job)
    popped = await job_queue.dequeue("dead-worker")
    assert popped is not None

    # Force expired lease in processing sorted set
    await job_queue.redis.zadd(PROCESSING_KEY, {"stale-1": time.time() - 5})
    recovered = await job_queue.recover_stale_jobs()
    assert recovered == 1

    repopped = await job_queue.dequeue("live-worker")
    assert repopped is not None
    assert repopped.job_id == "stale-1"
    assert repopped.retries == 1

    await job_queue.send_heartbeat("live-worker", ttl=30, active_tasks=1)
    workers = await job_queue.active_workers()
    assert len(workers) == 1
    assert workers[0]["worker_id"] == "live-worker"

    await job_queue.set_maintenance(True)
    assert await job_queue.is_maintenance() is True
    await job_queue.set_maintenance(False)
    assert await job_queue.is_maintenance() is False
