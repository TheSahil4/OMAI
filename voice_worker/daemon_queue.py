"""Bounded, observable queues used between voice daemon stages."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from time import monotonic
from typing import Generic, TypeVar

from voice_worker.daemon_contracts import QueueMetrics, QueueOverflowPolicy

T = TypeVar("T")


class QueueClosed(RuntimeError):
    pass


class BoundedStageQueue(Generic[T]):
    def __init__(
        self,
        name: str,
        capacity: int,
        policy: QueueOverflowPolicy = QueueOverflowPolicy.REJECT_NEW,
    ) -> None:
        if capacity < 1:
            raise ValueError("queue capacity must be positive")
        self.name = name
        self.policy = policy
        self.metrics = QueueMetrics(capacity=capacity)
        self._queue: asyncio.Queue[T] = asyncio.Queue(maxsize=capacity)
        self._closed = False

    @property
    def depth(self) -> int:
        return self._queue.qsize()

    def _sync_depth(self) -> None:
        self.metrics.depth = self.depth
        self.metrics.max_depth = max(self.metrics.max_depth, self.metrics.depth)

    def put_nowait(self, item: T, *, stale: bool = False) -> bool:
        if self._closed:
            return False
        if stale:
            self.metrics.rejected_stale += 1
            return False
        if self._queue.full():
            if self.policy == QueueOverflowPolicy.REJECT_NEW:
                self.metrics.dropped += 1
                return False
            try:
                self._queue.get_nowait()
                self._queue.task_done()
                self.metrics.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self._queue.put_nowait(item)
        self.metrics.enqueued += 1
        self._sync_depth()
        return True

    async def put(self, item: T, *, timeout: float = 0.1, stale: bool = False) -> bool:
        if stale:
            self.metrics.rejected_stale += 1
            return False
        if self.policy == QueueOverflowPolicy.DROP_OLDEST:
            return self.put_nowait(item)
        started = monotonic()
        try:
            await asyncio.wait_for(self._queue.put(item), timeout)
        except TimeoutError:
            self.metrics.timeouts += 1
            self.metrics.dropped += 1
            return False
        self.metrics.total_wait_ms += (monotonic() - started) * 1_000
        self.metrics.enqueued += 1
        self._sync_depth()
        return True

    async def get(self, *, timeout: float | None = None) -> T:
        if self._closed and self._queue.empty():
            raise QueueClosed(self.name)
        started = monotonic()
        try:
            item = await self._queue.get() if timeout is None else await asyncio.wait_for(self._queue.get(), timeout)
        except TimeoutError:
            self.metrics.timeouts += 1
            raise
        self.metrics.total_wait_ms += (monotonic() - started) * 1_000
        self.metrics.dequeued += 1
        self._queue.task_done()
        self._sync_depth()
        return item

    def discard(self, predicate: Callable[[T], bool] | None = None) -> int:
        kept: list[T] = []
        removed = 0
        while True:
            try:
                item = self._queue.get_nowait()
                self._queue.task_done()
            except asyncio.QueueEmpty:
                break
            if predicate is None or predicate(item):
                removed += 1
            else:
                kept.append(item)
        for item in kept:
            self._queue.put_nowait(item)
        self.metrics.dropped += removed
        self._sync_depth()
        return removed

    def close(self) -> None:
        self._closed = True
        self.discard()

    def snapshot(self) -> dict[str, int | float | str]:
        return {"name": self.name, "policy": self.policy.value, **self.metrics.as_dict()}
