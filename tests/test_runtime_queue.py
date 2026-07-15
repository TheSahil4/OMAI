"""Bounded concurrency and cancellation tests."""

import asyncio

import pytest

from app.backend.runtime.contracts import QueueState
from app.backend.runtime.runtime_queue import RuntimeQueueError, RuntimeRequestQueue


def test_queue_enforces_concurrency_one_and_fifo_order() -> None:
    async def scenario() -> None:
        queue = RuntimeRequestQueue(max_concurrency=1, max_queue_size=2)
        gate = asyncio.Event()
        order: list[str] = []

        async def operation(name: str) -> str:
            order.append(name)
            if name == "first":
                await gate.wait()
            return name

        first = asyncio.create_task(queue.execute("1", lambda: operation("first")))
        await asyncio.sleep(0)
        second = asyncio.create_task(queue.execute("2", lambda: operation("second")))
        await asyncio.sleep(0)
        assert order == ["first"]
        gate.set()
        assert await asyncio.gather(first, second) == ["first", "second"]

    asyncio.run(scenario())


def test_queue_full_is_rejected_and_bounded() -> None:
    async def scenario() -> None:
        queue = RuntimeRequestQueue(max_concurrency=1, max_queue_size=1)
        gate = asyncio.Event()
        first = asyncio.create_task(queue.execute("1", gate.wait))
        await asyncio.sleep(0)
        second = asyncio.create_task(queue.execute("2", gate.wait))
        await asyncio.sleep(0)
        with pytest.raises(RuntimeQueueError) as error:
            await queue.execute("3", gate.wait)
        assert error.value.state is QueueState.REJECTED
        assert queue.metrics().queued == 1
        gate.set()
        await asyncio.gather(first, second)

    asyncio.run(scenario())


def test_queue_timeout_expires_without_execution() -> None:
    async def scenario() -> None:
        queue = RuntimeRequestQueue(max_concurrency=1, max_queue_size=1, queue_timeout_ms=10)
        gate = asyncio.Event()
        first = asyncio.create_task(queue.execute("1", gate.wait))
        await asyncio.sleep(0)
        with pytest.raises(RuntimeQueueError) as error:
            await queue.execute("2", gate.wait)
        assert error.value.state is QueueState.EXPIRED
        gate.set()
        await first

    asyncio.run(scenario())


def test_queue_cancels_before_execution_and_removes_waiter() -> None:
    async def scenario() -> None:
        queue = RuntimeRequestQueue(max_concurrency=1, max_queue_size=1)
        gate = asyncio.Event()
        first = asyncio.create_task(queue.execute("1", gate.wait))
        await asyncio.sleep(0)
        second = asyncio.create_task(queue.execute("2", gate.wait))
        await asyncio.sleep(0)
        assert await queue.cancel("2")
        with pytest.raises(RuntimeQueueError) as error:
            await second
        assert error.value.state is QueueState.CANCELLED
        assert queue.metrics().queued == 0
        gate.set()
        await first

    asyncio.run(scenario())


def test_queue_cancels_running_request() -> None:
    async def scenario() -> None:
        queue = RuntimeRequestQueue()
        task = asyncio.create_task(queue.execute("1", asyncio.Event().wait))
        await asyncio.sleep(0)
        assert await queue.cancel("1")
        with pytest.raises(RuntimeQueueError):
            await task
        assert queue.state("1") is QueueState.CANCELLED

    asyncio.run(scenario())


def test_queue_rejects_duplicate_request_id_after_completion() -> None:
    async def scenario() -> None:
        queue = RuntimeRequestQueue()
        assert await queue.execute("same", lambda: asyncio.sleep(0, result="ok")) == "ok"
        with pytest.raises(RuntimeQueueError):
            await queue.execute("same", lambda: asyncio.sleep(0, result="duplicate"))

    asyncio.run(scenario())
