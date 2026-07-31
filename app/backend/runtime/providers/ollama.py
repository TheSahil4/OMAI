"""Primary local Ollama runtime provider."""

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from time import monotonic
from typing import Any
from urllib.parse import urlparse

from app.backend.ai.model_manager import ModelManager, ModelRegistration
from app.backend.ai.schemas import ModelStatus
from app.backend.core.system_log import SystemLog
from app.backend.runtime.contracts import (
    RuntimeCapability,
    RuntimeConfiguration,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeGenerationResult,
    RuntimeModelInfo,
    RuntimeModelStatus,
    RuntimeProvider,
    RuntimeResourceStatus,
    RuntimeStatus,
    RuntimeStreamChunk,
    TokenCount,
)
from app.backend.runtime.errors import RuntimeErrorMapper
from app.backend.runtime.transport import RuntimeTransport, UrllibRuntimeTransport


class OllamaRuntimeProvider(RuntimeProvider):
    runtime_id = "ollama"
    _capabilities = (
        RuntimeCapability.TEXT_GENERATION,
        RuntimeCapability.STREAMING,
        RuntimeCapability.CODE_GENERATION,
        RuntimeCapability.MODEL_LOADING,
        RuntimeCapability.MODEL_UNLOADING,
        RuntimeCapability.TOKENIZATION,
    )

    def __init__(
        self,
        configuration: RuntimeConfiguration,
        model_manager: ModelManager,
        *,
        transport: RuntimeTransport | None = None,
        system_log: SystemLog | None = None,
    ) -> None:
        self.configuration = configuration
        self.model_manager = model_manager
        self.transport = transport or UrllibRuntimeTransport()
        self.system_log = system_log or SystemLog(__name__)
        self.status = RuntimeStatus.STOPPED if configuration.enabled else RuntimeStatus.DISABLED
        self.active_model: str | None = None
        self.version: str | None = None
        self.recent_latency_ms: float | None = None
        self._tasks: dict[str, asyncio.Task[object]] = {}
        self._unsubscribe_model = self.model_manager.subscribe(self._on_model_state)
        self._validate_url()

    async def initialize(self) -> RuntimeStatus:
        if not self.configuration.enabled:
            return RuntimeStatus.DISABLED
        self.status = RuntimeStatus.INITIALIZING
        try:
            health = await self.transport.request_json("GET", self._url("/api/version"), timeout_seconds=2)
            self.version = str(health.get("version")) if health.get("version") is not None else None
            self.status = RuntimeStatus.DEGRADED
            self.system_log.event("runtime_initialized", metadata={"runtime_id": self.runtime_id})
        except Exception as exc:
            self.status = RuntimeStatus.UNAVAILABLE
            self.system_log.event(
                "runtime_unavailable",
                level=logging.WARNING,
                metadata={"runtime_id": self.runtime_id, "error_type": type(exc).__name__},
            )
        return self.status

    async def health_check(self) -> RuntimeResourceStatus:
        if not self.configuration.enabled:
            self.status = RuntimeStatus.DISABLED
            return await self.get_resource_status()
        try:
            await self.transport.request_json("GET", self._url("/api/version"), timeout_seconds=2)
            self.status = RuntimeStatus.READY if self._model_ready() else RuntimeStatus.DEGRADED
        except Exception:
            self.status = RuntimeStatus.UNAVAILABLE
        return await self.get_resource_status()

    async def list_models(self) -> tuple[RuntimeModelInfo, ...]:
        payload = await self.transport.request_json("GET", self._url("/api/tags"), timeout_seconds=5)
        models = payload.get("models", [])
        if not isinstance(models, list):
            raise ValueError("Invalid Ollama model list")
        return tuple(self._model_info(item) for item in models if isinstance(item, dict))

    async def get_model_info(self, model_id: str) -> RuntimeModelInfo:
        for model in await self.list_models():
            if model.model_id == model_id:
                return model
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.NOT_INSTALLED)

    async def load_model(self, model_id: str, options: Mapping[str, object] | None = None) -> RuntimeModelInfo:
        info = await self.get_model_info(model_id)
        if info.status is RuntimeModelStatus.NOT_INSTALLED:
            return info
        self._ensure_registered(model_id)
        await self.model_manager.load(model_id)
        try:
            await self.transport.request_json(
                "POST",
                self._url("/api/generate"),
                payload={
                    "model": model_id,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": self.configuration.idle_unload_ms / 1_000,
                },
                timeout_seconds=self.configuration.model_load_timeout_ms / 1_000,
            )
            self.active_model = model_id
            self.status = RuntimeStatus.READY
            await self.model_manager.mark_ready(model_id)
            self.system_log.event("model_loaded", metadata={"runtime_id": self.runtime_id, "model_id": model_id})
            return info.model_copy(update={"status": RuntimeModelStatus.READY})
        except Exception:
            if self.active_model == model_id:
                self.active_model = None
            self.status = RuntimeStatus.DEGRADED
            await self.model_manager.unload(model_id)
            raise

    async def unload_model(self, model_id: str) -> RuntimeModelInfo:
        await self.model_manager.unload(model_id)
        await self.transport.request_json(
            "POST",
            self._url("/api/generate"),
            payload={"model": model_id, "prompt": "", "keep_alive": 0},
            timeout_seconds=self.configuration.request_timeout_ms / 1_000,
        )
        if self.active_model == model_id:
            self.active_model = None
        self.system_log.event("model_unloaded", metadata={"runtime_id": self.runtime_id, "model_id": model_id})
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.UNLOADED)

    async def generate(self, request: RuntimeGenerationRequest) -> RuntimeGenerationResult:
        if self.status not in {RuntimeStatus.READY, RuntimeStatus.DEGRADED}:
            error = RuntimeErrorMapper.map(
                ConnectionError("Ollama is unavailable"),
                runtime_id=self.runtime_id,
                model_id=request.model_id,
                request_id=request.request_id,
            )
            return self._failure(request, error)
        task = asyncio.current_task()
        if task is not None:
            self._tasks[request.request_id] = task
        started = monotonic()
        try:
            if self.active_model != request.model_id:
                info = await self.get_model_info(request.model_id)
                if info.status is RuntimeModelStatus.NOT_INSTALLED:
                    error = RuntimeErrorMapper.map(
                        FileNotFoundError(request.model_id),
                        runtime_id=self.runtime_id,
                        model_id=request.model_id,
                        request_id=request.request_id,
                        default_code=RuntimeErrorCode.MODEL_NOT_INSTALLED,
                    ).model_copy(update={"code": RuntimeErrorCode.MODEL_NOT_INSTALLED, "fallback_allowed": True})
                    return self._failure(request, error)
                await self.load_model(request.model_id)
            payload = await asyncio.wait_for(
                self.transport.request_json(
                    "POST",
                    self._url(self._generation_path(request)),
                    payload=self._payload(request, stream=False),
                    timeout_seconds=request.timeout_ms / 1_000,
                ),
                timeout=request.timeout_ms / 1_000,
            )
            self.recent_latency_ms = (monotonic() - started) * 1_000
            return self._normalize(request, payload, self.recent_latency_ms)
        except BaseException as exc:
            default_code = (
                RuntimeErrorCode.MODEL_LOAD_FAILED
                if self.active_model != request.model_id
                else RuntimeErrorCode.INTERNAL_RUNTIME_ERROR
            )
            error = RuntimeErrorMapper.map(
                exc,
                runtime_id=self.runtime_id,
                model_id=request.model_id,
                request_id=request.request_id,
                default_code=default_code,
            )
            return self._failure(request, error)
        finally:
            self._tasks.pop(request.request_id, None)

    async def generate_stream(self, request: RuntimeGenerationRequest) -> AsyncIterator[RuntimeStreamChunk]:
        sequence = 0
        task = asyncio.current_task()
        if task is not None:
            self._tasks[request.request_id] = task
        try:
            if self.status not in {RuntimeStatus.READY, RuntimeStatus.DEGRADED}:
                raise ConnectionError("Ollama is unavailable")
            if self.active_model != request.model_id:
                info = await self.get_model_info(request.model_id)
                if info.status is RuntimeModelStatus.NOT_INSTALLED:
                    raise FileNotFoundError(request.model_id)
                if request.metadata.get("source") in {"voice-chat", "voice-daemon"}:
                    self._ensure_registered(request.model_id)
                    self.active_model = request.model_id
                    self.status = RuntimeStatus.READY
                    await self.model_manager.mark_ready(request.model_id)
                else:
                    await self.load_model(request.model_id)
            async for payload in self.transport.stream_json(
                "POST",
                self._url(self._generation_path(request)),
                payload=self._payload(request, stream=True),
                timeout_seconds=request.timeout_ms / 1_000,
            ):
                text = self._text(payload)
                done = payload.get("done") is True
                yield RuntimeStreamChunk(
                    request_id=request.request_id,
                    runtime=self.runtime_id,
                    model_id=request.model_id,
                    sequence=sequence,
                    text=text,
                    done=done,
                    finish_reason=str(payload.get("done_reason")) if payload.get("done_reason") else None,
                    prompt_tokens=self._integer(payload.get("prompt_eval_count")),
                    completion_tokens=self._integer(payload.get("eval_count")),
                    total_duration_ms=self._duration(payload.get("total_duration")),
                )
                sequence += 1
        except BaseException as exc:
            error = RuntimeErrorMapper.map(
                exc,
                runtime_id=self.runtime_id,
                model_id=request.model_id,
                request_id=request.request_id,
                default_code=RuntimeErrorCode.STREAM_INTERRUPTED,
            )
            if sequence > 0 and error.code is not RuntimeErrorCode.REQUEST_CANCELLED:
                error = error.model_copy(update={"code": RuntimeErrorCode.STREAM_INTERRUPTED, "retryable": True})
            yield RuntimeStreamChunk(
                request_id=request.request_id,
                runtime=self.runtime_id,
                model_id=request.model_id,
                sequence=sequence,
                done=True,
                error=error,
            )
        finally:
            self._tasks.pop(request.request_id, None)

    async def tokenize(self, text: str, model_id: str) -> TokenCount:
        return TokenCount(count=max(1, len(text.encode("utf-8")) // 4), exact=False, source="ollama_byte_estimate")

    async def cancel(self, request_id: str) -> bool:
        task = self._tasks.get(request_id)
        if task is None:
            return False
        task.cancel()
        return True

    def get_capabilities(self, model_id: str | None = None) -> tuple[RuntimeCapability, ...]:
        return self._capabilities

    async def get_resource_status(self) -> RuntimeResourceStatus:
        service_ready = self.status in {RuntimeStatus.READY, RuntimeStatus.DEGRADED, RuntimeStatus.BUSY}
        model_ready = self._model_ready()
        inference_ready = service_ready and model_ready and self.status is RuntimeStatus.READY
        return RuntimeResourceStatus(
            runtime_id=self.runtime_id,
            status=self.status,
            active_model=self.active_model,
            max_concurrency=self.configuration.max_concurrency,
            max_queue_size=self.configuration.max_queue_size,
            can_accept=inference_ready,
            service_ready=service_ready,
            model_ready=model_ready,
            inference_ready=inference_ready,
            provider_status=self.status,
            model_status=RuntimeModelStatus.READY if model_ready else RuntimeModelStatus.UNLOADED,
            recent_latency_ms=self.recent_latency_ms,
            capabilities=self._capabilities,
        )

    async def shutdown(self) -> None:
        self.status = RuntimeStatus.SHUTTING_DOWN
        for task in tuple(self._tasks.values()):
            task.cancel()
        self._tasks.clear()
        self._unsubscribe_model()
        self.status = RuntimeStatus.STOPPED

    def _validate_url(self) -> None:
        if self.configuration.base_url is None:
            raise ValueError("Ollama base URL is required")
        parsed = urlparse(str(self.configuration.base_url))
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Ollama must use a loopback HTTP(S) URL")

    def _ensure_registered(self, model_id: str) -> None:
        if not self.model_manager.contains(model_id):
            self.model_manager.register(
                ModelRegistration(
                    model_id,
                    tuple(capability.value for capability in self._capabilities),
                    idle_unload_seconds=self.configuration.idle_unload_ms / 1_000,
                )
            )

    def _on_model_state(self, model_id: str, status: ModelStatus) -> None:
        if status is ModelStatus.UNLOADED and self.active_model == model_id:
            self.active_model = None
            self.status = RuntimeStatus.DEGRADED
        self.system_log.event(
            "model_lifecycle_transition",
            metadata={"runtime_id": self.runtime_id, "model_id": model_id, "status": status},
        )

    def _model_ready(self) -> bool:
        model_id = self.configuration.model
        if not model_id or self.active_model != model_id or not self.model_manager.contains(model_id):
            return False
        return self.model_manager.status(model_id).service_status is ModelStatus.READY

    def _url(self, path: str) -> str:
        return f"{str(self.configuration.base_url).rstrip('/')}{path}"

    @staticmethod
    def _generation_path(request: RuntimeGenerationRequest) -> str:
        return "/api/chat" if request.messages else "/api/generate"

    @staticmethod
    def _payload(request: RuntimeGenerationRequest, *, stream: bool) -> dict[str, object]:
        payload: dict[str, object] = {
            "model": request.model_id,
            "stream": stream,
            "keep_alive": (
                "30m" if request.metadata.get("source") in {"voice-chat", "voice-daemon"} else "5m"
            ),
            "options": {
                "temperature": request.temperature,
                "top_p": request.top_p,
                "num_predict": request.max_tokens,
                "stop": list(request.stop_sequences),
            },
        }
        if request.metadata.get("source") in {"voice-chat", "voice-daemon"}:
            options = payload["options"]
            if isinstance(options, dict):
                options["num_ctx"] = 2_048
                options["num_batch"] = 256
        if request.messages:
            messages = [message.model_dump() for message in request.messages]
            if request.system_prompt:
                messages.insert(0, {"role": "system", "content": request.system_prompt})
            payload["messages"] = messages
        else:
            payload["prompt"] = request.prompt or ""
            if request.system_prompt:
                payload["system"] = request.system_prompt
        if request.response_format == "json":
            payload["format"] = "json"
        return payload

    def _normalize(
        self, request: RuntimeGenerationRequest, payload: Mapping[str, Any], latency_ms: float
    ) -> RuntimeGenerationResult:
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            status="COMPLETED",
            generated_text=self._text(payload),
            finish_reason=str(payload.get("done_reason")) if payload.get("done_reason") else None,
            prompt_tokens=self._integer(payload.get("prompt_eval_count")),
            completion_tokens=self._integer(payload.get("eval_count")),
            total_duration_ms=self._duration(payload.get("total_duration")) or latency_ms,
            load_duration_ms=self._duration(payload.get("load_duration")),
            provider_metadata={"version": self.version} if self.version else None,
        )

    def _failure(self, request: RuntimeGenerationRequest, error: Any) -> RuntimeGenerationResult:
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            status="CANCELLED" if error.code is RuntimeErrorCode.REQUEST_CANCELLED else "FAILED",
            fallback_requested=error.fallback_allowed,
            fallback_reason=error.code,
            error=error,
        )

    def _model_info(self, payload: Mapping[str, Any]) -> RuntimeModelInfo:
        model_id = payload.get("name") or payload.get("model")
        if not isinstance(model_id, str):
            raise ValueError("Ollama model entry has no name")
        size = payload.get("size")
        return RuntimeModelInfo(
            model_id=model_id,
            status=RuntimeModelStatus.READY if model_id == self.active_model else RuntimeModelStatus.UNLOADED,
            size_bytes=int(size) if isinstance(size, int | float) else None,
            capabilities=self._capabilities,
        )

    @staticmethod
    def _text(payload: Mapping[str, Any]) -> str:
        response = payload.get("response")
        if isinstance(response, str):
            return response
        message = payload.get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            return str(message["content"])
        if payload.get("done") is not True:
            raise ValueError("Ollama response has no text")
        return ""

    @staticmethod
    def _duration(value: object) -> float | None:
        return float(value) / 1_000_000 if isinstance(value, int | float) else None

    @staticmethod
    def _integer(value: object) -> int | None:
        return int(value) if isinstance(value, int | float) else None
