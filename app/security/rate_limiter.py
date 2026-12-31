"""Async Redis-backed sliding-window rate limiter with safe in-memory fallback."""

from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict, deque
from typing import Any

logger = logging.getLogger(__name__)


class RateLimiter:
    """Per-user sliding-window rate limiter backed by Redis (with local fallback)."""

    def __init__(
        self,
        max_requests: int = 10,
        window_seconds: int = 60,
        redis_client: Any | None = None,
        key_prefix: str = "jt:rl",
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._redis = redis_client
        self._prefix = key_prefix
        self._local_windows: dict[str, deque[float]] = defaultdict(deque)

    async def is_allowed(self, subject_id: int | str) -> tuple[bool, float]:
        """Check whether subject_id is allowed to perform a request.

        Returns (allowed, retry_after_seconds).
        """
        key = f"{self._prefix}:{subject_id}"
        now = time.time()
        window_start = now - self.window_seconds

        if self._redis is not None:
            try:
                member = f"{now}:{uuid.uuid4().hex[:8]}"
                async with self._redis.pipeline(transaction=True) as pipe:
                    pipe.zremrangebyscore(key, 0, window_start)
                    pipe.zcard(key)
                    pipe.zadd(key, {member: now})
                    pipe.expire(key, self.window_seconds + 1)
                    results = await pipe.execute()

                current_count = int(results[1])
                if current_count >= self.max_requests:
                    # Remove the speculatively added entry
                    await self._redis.zrem(key, member)
                    oldest = await self._redis.zrange(key, 0, 0, withscores=True)
                    retry_after = (
                        max(1.0, (oldest[0][1] + self.window_seconds) - now)
                        if oldest
                        else float(self.window_seconds)
                    )
                    return False, round(retry_after, 1)
                return True, 0.0
            except Exception as exc:
                logger.warning("Redis rate limiter failed, using local fallback: %s", exc)

        # In-memory sliding window fallback
        dq = self._local_windows[key]
        while dq and dq[0] <= window_start:
            dq.popleft()
        if len(dq) >= self.max_requests:
            retry_after = max(1.0, (dq[0] + self.window_seconds) - now)
            return False, round(retry_after, 1)
        dq.append(now)
        return True, 0.0
