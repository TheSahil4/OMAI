"""Stable execution boundary between Stage 8 routing and runtime providers."""

import asyncio
from collections.abc import AsyncIterator
from time import monotonic

from app.backend.core.system_log import SystemLog
from app.backend.runtime.contracts import (
    RuntimeCapability,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeGenerationResult,
    RuntimeResourceStatus,
    RuntimeStatus,
    RuntimeStreamChunk,
)
from app.backend.runtime.errors import RuntimeErrorMapper
from app.backend.runtime.health import RuntimeHealthMonitor
from app.backend.runtime.registry import RuntimeRegistry
from app.backend.runtime.runtime_queue import RuntimeQueueError, RuntimeRequestQueue


class RuntimeManager:
    def __init__(
        self,
        registry: RuntimeRegistry,
        health_monitor: RuntimeHealthMonitor,
        *,
        maximum_fallback_depth: int = 1,
        system_log: SystemLog | None = None,
    ) -> None:
        self.registry = registry
        self.health_monitor = health_monitor
        self.maximum_fallback_depth = maximum_fallback_depth
        self.system_log = system_log or SystemLog(__name__)
        self._queues: dict[str, RuntimeRequestQueue] = {}
        self._initialization: asyncio.Task[dict[str, RuntimeStatus]] | None = None

    def register_queue(self, runtime_id: str, queue: RuntimeRequestQueue) -> None:
        self.registry.get(runtime_id)
        self._queues[runtime_id] = queue

    def initialize_background(self) -> asyncio.Task[dict[str, RuntimeStatus]]:
        if self._initialization is None:
            self._initialization = asyncio.create_task(self.initialize())
        return self._initialization

    async def initialize(self) -> dict[str, RuntimeStatus]:
        async def initialize_provider(runtime_id: str) -> tuple[str, RuntimeStatus]:
            provider = self.registry.get(runtime_id)
            try:
                state = await provider.initialize()
            except Exception as exc:
                state = RuntimeStatus.ERROR
                self.system_log.failure("runtime_initialization_failed", exc, metadata={"runtime_id": runtime_id})
            self.registry.set_state(runtime_id, state)
            return runtime_id, state

        results = await asyncio.gather(
            *(initialize_provider(registration.provider.runtime_id) for registration in self.registry.configured())
        )
        self.health_monitor.start()
        return dict(results)

    async def dispatch(
        self,
        runtime_id: str,
        request: RuntimeGenerationRequest,
        *,
        required_capability: RuntimeCapability = RuntimeCapability.TEXT_GENERATION,
    ) -> RuntimeGenerationResult:
        provider = self.registry.get(runtime_id)
        if runtime_id in request.attempted_runtimes or request.fallback_depth > self.maximum_fallback_depth:
            return self._rejected(request, runtime_id, RuntimeErrorCode.REQUEST_REJECTED, "Recursive fallback rejected")
        if required_capability not in provider.get_capabilities(request.model_id):
            return self._rejected(
                request, runtime_id, RuntimeErrorCode.CAPABILITY_NOT_SUPPORTED, "Runtime capability is unavailable"
            )
        state = self.registry.state(runtime_id)
        if state not in {RuntimeStatus.READY, RuntimeStatus.DEGRADED, RuntimeStatus.BUSY}:
            return self._rejected(request, runtime_id, RuntimeErrorCode.RUNTIME_UNAVAILABLE, "Runtime is unavailable")
        queue = self._queues[runtime_id]
        started = monotonic()
        self.system_log.event(
            "runtime_request_started",
            metadata={"request_id": request.request_id, "runtime_id": runtime_id, "model_id": request.model_id},
        )
        try:
            result = await queue.execute(request.request_id, lambda: provider.generate(request))
            latency = (monotonic() - started) * 1_000
            self.system_log.event(
                "runtime_request_finished",
                metadata={
                    "request_id": request.request_id,
                    "runtime_id": runtime_id,
                    "model_id": request.model_id,
                    "latency_ms": round(latency),
                    "queue_depth": queue.metrics().queued,
                },
            )
            return result.model_copy(update={"queue_duration_ms": result.queue_duration_ms or 0})
        except RuntimeQueueError as exc:
            code = RuntimeErrorCode.QUEUE_TIMEOUT if exc.state.value == "EXPIRED" else RuntimeErrorCode.QUEUE_FULL
            return self._rejected(request, runtime_id, code, str(exc))

    async def generate_stream(
        self, runtime_id: str, request: RuntimeGenerationRequest
    ) -> AsyncIterator[RuntimeStreamChunk]:
        provider = self.registry.get(runtime_id)
        unavailable = self.registry.state(runtime_id) not in {
            RuntimeStatus.READY,
            RuntimeStatus.DEGRADED,
            RuntimeStatus.BUSY,
        }
        recursive = runtime_id in request.attempted_runtimes or request.fallback_depth > self.maximum_fallback_depth
        if unavailable or recursive or RuntimeCapability.STREAMING not in provider.get_capabilities(request.model_id):
            code = RuntimeErrorCode.RUNTIME_UNAVAILABLE if unavailable else RuntimeErrorCode.REQUEST_REJECTED
            if not unavailable and not recursive:
                code = RuntimeErrorCode.CAPABILITY_NOT_SUPPORTED
            result = self._rejected(request, runtime_id, code, "Streaming is unavailable")
            yield RuntimeStreamChunk(
                request_id=request.request_id,
                runtime=runtime_id,
                model_id=request.model_id,
                sequence=0,
                done=True,
                error=result.error,
            )
            return
        output: asyncio.Queue[RuntimeStreamChunk | None] = asyncio.Queue()

        async def produce() -> None:
            async for chunk in provider.generate_stream(request):
                await output.put(chunk)
            await output.put(None)

        task = asyncio.create_task(self._queues[runtime_id].execute(request.request_id, produce))
        try:
            while True:
                chunk = await output.get()
                if chunk is None:
                    break
                yield chunk
        finally:
            if not task.done():
                await self.cancel(runtime_id, request.request_id)
            await asyncio.gather(task, return_exceptions=True)

    async def cancel(self, runtime_id: str, request_id: str) -> bool:
        provider = self.registry.get(runtime_id)
        queue_cancelled, provider_cancelled = await asyncio.gather(
            self._queues[runtime_id].cancel(request_id), provider.cancel(request_id)
        )
        self.system_log.event(
            "runtime_request_cancelled",
            metadata={"request_id": request_id, "runtime_id": runtime_id},
        )
        return queue_cancelled or provider_cancelled

    async def resource_status(self, runtime_id: str) -> RuntimeResourceStatus:
        provider = self.registry.get(runtime_id)
        resource = await provider.get_resource_status()
        metrics = self._queues[runtime_id].metrics()
        return resource.model_copy(
            update={
                "queue_depth": metrics.queued,
                "max_queue_size": metrics.capacity,
                "max_concurrency": metrics.max_concurrency,
                "can_accept": resource.can_accept and metrics.queued < metrics.capacity,
            }
        )

    async def health(self) -> dict[str, RuntimeResourceStatus]:
        results = await asyncio.gather(
            *(self.resource_status(registration.provider.runtime_id) for registration in self.registry.configured())
        )
        return {resource.runtime_id: resource for resource in results}

    async def shutdown(self) -> None:
        await self.health_monitor.stop()
        await asyncio.gather(*(provider.shutdown() for provider in self.registry.enabled()), return_exceptions=True)

    def _rejected(
        self,
        request: RuntimeGenerationRequest,
        runtime_id: str,
        code: RuntimeErrorCode,
        diagnostic: str,
    ) -> RuntimeGenerationResult:
        error = RuntimeErrorMapper.map(
            RuntimeError(diagnostic),
            runtime_id=runtime_id,
            model_id=request.model_id,
            request_id=request.request_id,
            default_code=code,
        ).model_copy(update={"code": code, "fallback_allowed": True})
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=runtime_id,
            model_id=request.model_id,
            status="FAILED",
            fallback_requested=True,
            fallback_reason=code,
            error=error,
        )
