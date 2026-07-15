"""Bounded fair asynchronous request queue with cancellation and deduplication."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import TypeVar

from app.backend.runtime.contracts import QueueState

T = TypeVar("T")


class RuntimeQueueError(RuntimeError):
    def __init__(self, state: QueueState, message: str) -> None:
        super().__init__(message)
        self.state = state


@dataclass(frozen=True)
class RuntimeQueueMetrics:
    running: int
    queued: int
    capacity: int
    max_concurrency: int


class RuntimeRequestQueue:
    def __init__(
        self,
        *,
        max_concurrency: int = 1,
        max_queue_size: int = 8,
        queue_timeout_ms: int = 30_000,
        history_limit: int = 4_096,
    ) -> None:
        if max_concurrency < 1 or max_queue_size < 0:
            raise ValueError("Invalid queue limits")
        self.max_concurrency = max_concurrency
        self.max_queue_size = max_queue_size
        self.queue_timeout_ms = queue_timeout_ms
        self.history_limit = history_limit
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._states: dict[str, QueueState] = {}
        self._tasks: dict[str, asyncio.Task[object]] = {}
        self._running = 0
        self._queued = 0
        self._lock = asyncio.Lock()

    async def execute(self, request_id: str, operation: Callable[[], Awaitable[T]]) -> T:
        async with self._lock:
            if request_id in self._states:
                raise RuntimeQueueError(QueueState.REJECTED, "Duplicate request ID")
            if self._running >= self.max_concurrency and self._queued >= self.max_queue_size:
                self._states[request_id] = QueueState.REJECTED
                self._prune_history()
                raise RuntimeQueueError(QueueState.REJECTED, "Runtime queue is full")
            self._states[request_id] = QueueState.ACCEPTED
            self._queued += 1
            self._states[request_id] = QueueState.QUEUED
            current = asyncio.current_task()
            if current is not None:
                self._tasks[request_id] = current
        queued_at = monotonic()
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=self.queue_timeout_ms / 1_000)
        except TimeoutError as exc:
            async with self._lock:
                self._queued -= 1
                self._states[request_id] = QueueState.EXPIRED
                self._prune_history()
            raise RuntimeQueueError(QueueState.EXPIRED, "Runtime queue wait expired") from exc
        except asyncio.CancelledError as exc:
            async with self._lock:
                self._queued -= 1
                self._tasks.pop(request_id, None)
                self._states[request_id] = QueueState.CANCELLED
                self._prune_history()
            raise RuntimeQueueError(QueueState.CANCELLED, "Request was cancelled while queued") from exc
        async with self._lock:
            self._queued -= 1
            if self._states[request_id] is QueueState.CANCELLED:
                self._semaphore.release()
                raise RuntimeQueueError(QueueState.CANCELLED, "Request was cancelled before execution")
            self._running += 1
            self._states[request_id] = QueueState.RUNNING
        try:
            result = await operation()
            self._states[request_id] = QueueState.COMPLETED
            return result
        except asyncio.CancelledError as exc:
            self._states[request_id] = QueueState.CANCELLED
            raise RuntimeQueueError(QueueState.CANCELLED, "Runtime request cancelled") from exc
        except Exception:
            self._states[request_id] = QueueState.FAILED
            raise
        finally:
            async with self._lock:
                self._tasks.pop(request_id, None)
                self._running -= 1
                self._semaphore.release()
                self._prune_history()
            _ = queued_at

    async def cancel(self, request_id: str) -> bool:
        async with self._lock:
            state = self._states.get(request_id)
            if state not in {QueueState.ACCEPTED, QueueState.QUEUED, QueueState.RUNNING}:
                return False
            self._states[request_id] = QueueState.CANCELLED
            task = self._tasks.get(request_id)
            if task is not None:
                task.cancel()
            return True

    def state(self, request_id: str) -> QueueState | None:
        return self._states.get(request_id)

    def metrics(self) -> RuntimeQueueMetrics:
        return RuntimeQueueMetrics(self._running, self._queued, self.max_queue_size, self.max_concurrency)

    def _prune_history(self) -> None:
        terminal = {
            QueueState.COMPLETED,
            QueueState.CANCELLED,
            QueueState.EXPIRED,
            QueueState.REJECTED,
            QueueState.FAILED,
        }
        while len(self._states) > self.history_limit:
            removable = next(
                (
                    request_id
                    for request_id, state in self._states.items()
                    if state in terminal and request_id not in self._tasks
                ),
                None,
            )
            if removable is None:
                break
            self._states.pop(removable, None)
