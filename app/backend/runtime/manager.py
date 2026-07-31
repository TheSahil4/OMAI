"""Stable execution boundary between Stage 8 routing and runtime providers."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from time import monotonic

from app.backend.core.system_log import SystemLog
from app.backend.runtime.contracts import (
    QueueState,
    RuntimeCapability,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeGenerationResult,
    RuntimeModelBinding,
    RuntimeModelStatus,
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
        self._activation_locks: dict[str, asyncio.Lock] = {}
        self._initialization: asyncio.Task[dict[str, RuntimeStatus]] | None = None

    def register_queue(self, runtime_id: str, queue: RuntimeRequestQueue) -> None:
        self.registry.get(runtime_id)
        self._queues[runtime_id] = queue
        self._activation_locks.setdefault(runtime_id, asyncio.Lock())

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

    async def ensure_model_ready(self, runtime_id: str = "ollama", model_id: str | None = None) -> RuntimeModelBinding:
        """Activate one configured model exactly once and return its verified binding."""
        provider = self.registry.get(runtime_id)
        configuration = getattr(provider, "configuration", None)
        configured_model = getattr(configuration, "model", None)
        candidate = model_id if model_id is not None else configured_model
        resolved_model = candidate.strip() if isinstance(candidate, str) else ""
        if not resolved_model:
            raise RuntimeReadinessError(RuntimeErrorCode.CONFIGURATION_INVALID, "No runtime model is configured")
        timeout_ms = getattr(configuration, "model_load_timeout_ms", 120_000)
        lock = self._activation_locks.setdefault(runtime_id, asyncio.Lock())
        try:
            async with asyncio.timeout(float(timeout_ms) / 1_000):
                existing = await self._verified_binding(runtime_id, resolved_model)
                if existing is not None:
                    return existing
                async with lock:
                    existing = await self._verified_binding(runtime_id, resolved_model)
                    if existing is not None:
                        return existing

                    health = await provider.health_check()
                    self.registry.set_state(runtime_id, health.status)
                    if not health.service_ready:
                        raise RuntimeReadinessError(
                            RuntimeErrorCode.RUNTIME_UNAVAILABLE, "Runtime service is unavailable"
                        )

                    info = await provider.get_model_info(resolved_model)
                    if info.status is RuntimeModelStatus.NOT_INSTALLED:
                        self.registry.clear_model_binding(runtime_id)
                        raise RuntimeReadinessError(
                            RuntimeErrorCode.MODEL_NOT_INSTALLED, f"Model is not installed: {resolved_model}"
                        )

                    try:
                        await provider.load_model(resolved_model)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        self.registry.clear_model_binding(runtime_id)
                        raise RuntimeReadinessError(
                            RuntimeErrorCode.MODEL_LOAD_FAILED, "Configured model failed to load"
                        ) from exc

                    verified = await provider.get_resource_status()
                    if (
                        verified.active_model != resolved_model
                        or not verified.model_ready
                        or not verified.inference_ready
                    ):
                        self.registry.clear_model_binding(runtime_id)
                        raise RuntimeReadinessError(
                            RuntimeErrorCode.MODEL_LOAD_FAILED, "Configured model binding was not verified"
                        )

                    self.registry.bind_model(runtime_id, resolved_model)
                    self.registry.set_state(runtime_id, RuntimeStatus.READY)
                    binding = await self._verified_binding(runtime_id, resolved_model)
                    if binding is None:
                        raise RuntimeReadinessError(
                            RuntimeErrorCode.MODEL_LOAD_FAILED, "Registry model binding was not persisted"
                        )
                    return binding
        except TimeoutError as exc:
            self.registry.clear_model_binding(runtime_id)
            raise RuntimeReadinessError(RuntimeErrorCode.REQUEST_TIMEOUT, "Model activation timed out") from exc

    async def _verified_binding(self, runtime_id: str, model_id: str) -> RuntimeModelBinding | None:
        provider = self.registry.get(runtime_id)
        resource = await provider.get_resource_status()
        if (
            not resource.service_ready
            or not resource.model_ready
            or not resource.inference_ready
            or resource.active_model != model_id
            or self.registry.active_model(runtime_id) != model_id
        ):
            return None
        return RuntimeModelBinding(
            runtime_id=runtime_id,
            active_model=model_id,
            status=RuntimeStatus.READY,
            provider_status=resource.provider_status or resource.status,
            model_status=resource.model_status,
            service_ready=True,
            model_ready=True,
            inference_ready=True,
        )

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
        try:
            await self.ensure_model_ready(runtime_id, request.model_id)
        except RuntimeReadinessError as exc:
            return self._rejected(request, runtime_id, exc.code, str(exc))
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
            code = self._queue_error_code(exc)
            return self._rejected(request, runtime_id, code, str(exc))

    async def generate_stream(
        self, runtime_id: str, request: RuntimeGenerationRequest
    ) -> AsyncIterator[RuntimeStreamChunk]:
        provider = self.registry.get(runtime_id)
        recursive = runtime_id in request.attempted_runtimes or request.fallback_depth > self.maximum_fallback_depth
        if recursive or RuntimeCapability.STREAMING not in provider.get_capabilities(request.model_id):
            code = RuntimeErrorCode.REQUEST_REJECTED if recursive else RuntimeErrorCode.CAPABILITY_NOT_SUPPORTED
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
        if not self._is_voice_stream_request(request):
            try:
                await self.ensure_model_ready(runtime_id, request.model_id)
            except RuntimeReadinessError as exc:
                result = self._rejected(request, runtime_id, exc.code, str(exc))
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

        task = asyncio.create_task(self._queues[runtime_id].execute(request.request_id, produce))
        task.add_done_callback(lambda _: output.put_nowait(None))
        next_sequence = 0
        stream_started = False
        task_observed = False
        try:
            while True:
                chunk = await output.get()
                if chunk is None:
                    break
                next_sequence = chunk.sequence + 1
                stream_started = stream_started or bool(chunk.text) or not chunk.done
                yield chunk
            await task
            task_observed = True
        except RuntimeQueueError as exc:
            task_observed = True
            code = self._queue_error_code(exc)
            result = self._rejected(request, runtime_id, code, str(exc))
            yield RuntimeStreamChunk(
                request_id=request.request_id,
                runtime=runtime_id,
                model_id=request.model_id,
                sequence=next_sequence,
                done=True,
                error=result.error,
            )
        except asyncio.CancelledError:
            task_observed = True
            raise
        except Exception as exc:
            task_observed = True
            default_code = (
                RuntimeErrorCode.STREAM_INTERRUPTED
                if stream_started
                else RuntimeErrorCode.RUNTIME_INITIALIZATION_FAILED
            )
            error = RuntimeErrorMapper.map(
                exc,
                runtime_id=runtime_id,
                model_id=request.model_id,
                request_id=request.request_id,
                default_code=default_code,
            )
            yield RuntimeStreamChunk(
                request_id=request.request_id,
                runtime=runtime_id,
                model_id=request.model_id,
                sequence=next_sequence,
                done=True,
                error=error,
            )
        finally:
            if not task.done():
                await self.cancel(runtime_id, request.request_id)
                task.cancel()
            if not task_observed:
                with suppress(asyncio.CancelledError):
                    await task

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

    @staticmethod
    def _queue_error_code(error: RuntimeQueueError) -> RuntimeErrorCode:
        if error.state is QueueState.EXPIRED:
            return RuntimeErrorCode.QUEUE_TIMEOUT
        if error.state is QueueState.CANCELLED:
            return RuntimeErrorCode.REQUEST_CANCELLED
        return RuntimeErrorCode.QUEUE_FULL

    @staticmethod
    def _is_voice_stream_request(request: RuntimeGenerationRequest) -> bool:
        """Voice fast-route streams should not be blocked by eager model activation.

        The always-on voice daemon uses a small, already-installed local Ollama model
        for low latency.  Ollama itself can load/serve it on the first streamed chat
        request, while the provider still validates model installation and runtime
        health.  Keeping RuntimeManager's eager activation for non-voice requests
        preserves the stricter Stage 8-13 behavior.
        """
        source = str(request.metadata.get("source") or "")
        route = str(request.metadata.get("route") or "")
        return source in {"voice-chat", "voice-daemon"} or route == "voice-fast"


class RuntimeReadinessError(RuntimeError):
    def __init__(self, code: RuntimeErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
