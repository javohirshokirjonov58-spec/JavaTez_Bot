"""Async Redis client factory with connection pooling and healthchecks."""

from __future__ import annotations

import logging

from redis.asyncio import ConnectionPool, Redis

logger = logging.getLogger(__name__)


class RedisManager:
    """Manages an asynchronous Redis connection pool."""

    def __init__(self, redis_url: str, max_connections: int = 50) -> None:
        self.redis_url = redis_url
        self.pool = ConnectionPool.from_url(
            redis_url,
            max_connections=max_connections,
            decode_responses=True,
            socket_connect_timeout=5.0,
            socket_timeout=10.0,
            retry_on_timeout=True,
            health_check_interval=30,
        )
        self.client: Redis = Redis(connection_pool=self.pool)

    async def ping(self) -> bool:
        """Verify Redis connectivity."""
        try:
            return bool(await self.client.ping())
        except Exception as exc:
            logger.error("Redis health check failed: %s", exc)
            return False

    async def close(self) -> None:
        """Gracefully close Redis client and underlying pool."""
        await self.client.aclose()
        await self.pool.aclose()
