"""Redis-backed event distribution shared by gRPC and WebSocket processes."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from enum import Enum
from typing import Self, cast

from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis

from app.backend.core.config import settings

logger = logging.getLogger(__name__)


class EventType(str, Enum):
    """Network-safe event categories used by agents and clients."""

    STATUS = "status"
    TOKEN_USAGE = "token_usage"
    OUTPUT = "output"
    ERROR = "error"
    COMPLETED = "completed"


class TaskEvent(BaseModel):
    """Validated event envelope distributed through Redis."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str = Field(min_length=1, max_length=128)
    event_type: EventType
    sequence: int = Field(default=0, ge=0)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: str = Field(default="", max_length=1_000_000)
    tokens_consumed: int = Field(default=0, ge=0)


class RedisEventBus:
    """Publish and subscribe to per-task event streams using Redis Pub/Sub."""

    channel_prefix = "omai:task-events:"

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @classmethod
    def from_settings(cls) -> Self:
        redis = cast(Redis, Redis.from_url(str(settings.redis_url), decode_responses=True))
        return cls(redis)

    async def publish(self, event: TaskEvent) -> int:
        """Publish a validated event and return the subscriber count."""
        channel = self._channel(event.task_id)
        subscribers = await self._redis.publish(channel, event.model_dump_json())
        return int(subscribers)

    async def subscribe(self, task_id: str) -> AsyncGenerator[TaskEvent, None]:
        """Yield validated events for one task until the consumer disconnects."""
        channel = self._channel(task_id)
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(channel)
        logger.info("Subscribed to task event stream", extra={"task_id": task_id})
        try:
            while True:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if message is None:
                    await asyncio.sleep(0)
                    continue
                data = message.get("data")
                if isinstance(data, str):
                    yield TaskEvent.model_validate_json(data)
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()  # type: ignore[no-untyped-call]
            logger.info("Unsubscribed from task event stream", extra={"task_id": task_id})

    async def close(self) -> None:
        """Close the underlying Redis connection pool."""
        await self._redis.aclose()

    @classmethod
    def _channel(cls, task_id: str) -> str:
        if not task_id or len(task_id) > 128:
            raise ValueError("task_id must contain between 1 and 128 characters")
        return f"{cls.channel_prefix}{task_id}"
