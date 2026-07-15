"""Non-overlapping runtime health checks with backoff and transition events."""

import asyncio
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.backend.core.system_log import SystemLog
from app.backend.runtime.contracts import RuntimeProvider, RuntimeStatus
from app.backend.runtime.registry import RuntimeRegistry


@dataclass(frozen=True)
class RuntimeHealthRecord:
    status: RuntimeStatus
    last_success: datetime | None = None
    failure_count: int = 0


class RuntimeHealthMonitor:
    def __init__(
        self,
        registry: RuntimeRegistry,
        *,
        interval_seconds: float = 15,
        maximum_backoff_seconds: float = 300,
        jitter_ratio: float = 0.1,
        system_log: SystemLog | None = None,
    ) -> None:
        self.registry = registry
        self.interval_seconds = interval_seconds
        self.maximum_backoff_seconds = maximum_backoff_seconds
        self.jitter_ratio = jitter_ratio
        self.system_log = system_log or SystemLog(__name__)
        self.records: dict[str, RuntimeHealthRecord] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._listeners: list[Callable[[str, RuntimeHealthRecord], None]] = []
        self._stopping = False

    def start(self) -> None:
        self._stopping = False
        for provider in self.registry.enabled():
            if provider.runtime_id not in self._tasks:
                self._tasks[provider.runtime_id] = asyncio.create_task(self._monitor(provider))

    async def stop(self) -> None:
        self._stopping = True
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()

    def subscribe(self, listener: Callable[[str, RuntimeHealthRecord], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    async def check_once(self, provider: RuntimeProvider) -> RuntimeHealthRecord:
        previous = self.records.get(provider.runtime_id)
        try:
            resource = await provider.health_check()
            success = resource.status in {RuntimeStatus.READY, RuntimeStatus.DEGRADED, RuntimeStatus.BUSY}
            record = RuntimeHealthRecord(
                resource.status,
                datetime.now(UTC) if success else previous.last_success if previous else None,
                0 if success else (previous.failure_count if previous else 0) + 1,
            )
        except Exception:
            record = RuntimeHealthRecord(
                RuntimeStatus.UNAVAILABLE,
                previous.last_success if previous else None,
                (previous.failure_count if previous else 0) + 1,
            )
        self.records[provider.runtime_id] = record
        self.registry.set_state(provider.runtime_id, record.status)
        if previous is None or previous.status is not record.status:
            self.system_log.event(
                "runtime_health_transition",
                metadata={"runtime_id": provider.runtime_id, "status": record.status, "failures": record.failure_count},
            )
            for listener in tuple(self._listeners):
                listener(provider.runtime_id, record)
        return record

    async def _monitor(self, provider: RuntimeProvider) -> None:
        while not self._stopping:
            record = await self.check_once(provider)
            multiplier = 2 ** min(record.failure_count, 5)
            delay = min(self.interval_seconds * multiplier, self.maximum_backoff_seconds)
            delay *= 1 + random.uniform(-self.jitter_ratio, self.jitter_ratio)  # noqa: S311
            try:
                await asyncio.sleep(max(0.1, delay))
            except asyncio.CancelledError:
                return
