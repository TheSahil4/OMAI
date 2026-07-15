"""Disabled-by-default OpenAI-compatible vLLM remote provider."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any
from urllib.parse import urlparse

from pydantic import SecretStr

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


class VLLMRuntimeProvider(RuntimeProvider):
    runtime_id = "vllm"
    _capabilities = (
        RuntimeCapability.TEXT_GENERATION,
        RuntimeCapability.STREAMING,
        RuntimeCapability.CODE_GENERATION,
        RuntimeCapability.JSON_OUTPUT,
    )

    def __init__(
        self,
        configuration: RuntimeConfiguration,
        *,
        api_key: SecretStr | None = None,
        transport: RuntimeTransport | None = None,
    ) -> None:
        self.configuration = configuration
        self.api_key = api_key
        self.transport = transport or UrllibRuntimeTransport()
        self.status = RuntimeStatus.STOPPED if configuration.enabled else RuntimeStatus.DISABLED
        self._tasks: dict[str, asyncio.Task[object]] = {}
        if configuration.enabled:
            self._validate_url()

    async def initialize(self) -> RuntimeStatus:
        if not self.configuration.enabled:
            self.status = RuntimeStatus.DISABLED
            return self.status
        self.status = RuntimeStatus.INITIALIZING
        try:
            await self._models_payload()
            self.status = RuntimeStatus.READY
        except Exception:
            self.status = RuntimeStatus.UNAVAILABLE
        return self.status

    async def health_check(self) -> RuntimeResourceStatus:
        if not self.configuration.enabled:
            self.status = RuntimeStatus.DISABLED
        else:
            try:
                await self._models_payload()
                self.status = RuntimeStatus.READY
            except Exception:
                self.status = RuntimeStatus.UNAVAILABLE
        return await self.get_resource_status()

    async def list_models(self) -> tuple[RuntimeModelInfo, ...]:
        if not self.configuration.enabled:
            return ()
        payload = await self._models_payload()
        data = payload.get("data", [])
        if not isinstance(data, list):
            raise ValueError("Invalid vLLM model list")
        return tuple(
            RuntimeModelInfo(model_id=str(item["id"]), status=RuntimeModelStatus.READY, capabilities=self._capabilities)
            for item in data
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        )

    async def get_model_info(self, model_id: str) -> RuntimeModelInfo:
        for model in await self.list_models():
            if model.model_id == model_id:
                return model
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.NOT_INSTALLED)

    async def load_model(self, model_id: str, options: Mapping[str, object] | None = None) -> RuntimeModelInfo:
        return await self.get_model_info(model_id)

    async def unload_model(self, model_id: str) -> RuntimeModelInfo:
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.UNLOADED)

    async def generate(self, request: RuntimeGenerationRequest) -> RuntimeGenerationResult:
        if not self.configuration.enabled:
            return self._disabled(request)
        task = asyncio.current_task()
        if task is not None:
            self._tasks[request.request_id] = task
        try:
            payload = await asyncio.wait_for(
                self.transport.request_json(
                    "POST",
                    self._url("/v1/chat/completions"),
                    payload=self._payload(request, stream=False),
                    headers=self._headers(),
                    timeout_seconds=request.timeout_ms / 1_000,
                ),
                timeout=request.timeout_ms / 1_000,
            )
            return self._normalize(request, payload)
        except BaseException as exc:
            error = RuntimeErrorMapper.map(
                exc, runtime_id=self.runtime_id, model_id=request.model_id, request_id=request.request_id
            )
            return RuntimeGenerationResult(
                request_id=request.request_id,
                runtime=self.runtime_id,
                model_id=request.model_id,
                status="FAILED",
                fallback_requested=error.fallback_allowed,
                fallback_reason=error.code,
                error=error,
            )
        finally:
            self._tasks.pop(request.request_id, None)

    async def generate_stream(self, request: RuntimeGenerationRequest) -> AsyncIterator[RuntimeStreamChunk]:
        if not self.configuration.enabled:
            yield RuntimeStreamChunk(
                request_id=request.request_id,
                runtime=self.runtime_id,
                model_id=request.model_id,
                sequence=0,
                done=True,
                error=self._disabled(request).error,
            )
            return
        sequence = 0
        try:
            async for payload in self.transport.stream_json(
                "POST",
                self._url("/v1/chat/completions"),
                payload=self._payload(request, stream=True),
                headers=self._headers(),
                timeout_seconds=request.timeout_ms / 1_000,
            ):
                choices = payload.get("choices")
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                    raise ValueError("Malformed vLLM stream response")
                choice = choices[0]
                delta = choice.get("delta", {})
                text = delta.get("content", "") if isinstance(delta, dict) else ""
                yield RuntimeStreamChunk(
                    request_id=request.request_id,
                    runtime=self.runtime_id,
                    model_id=request.model_id,
                    sequence=sequence,
                    text=str(text or ""),
                    done=choice.get("finish_reason") is not None,
                    finish_reason=str(choice["finish_reason"]) if choice.get("finish_reason") else None,
                )
                sequence += 1
        except BaseException as exc:
            yield RuntimeStreamChunk(
                request_id=request.request_id,
                runtime=self.runtime_id,
                model_id=request.model_id,
                sequence=sequence,
                done=True,
                error=RuntimeErrorMapper.map(
                    exc,
                    runtime_id=self.runtime_id,
                    model_id=request.model_id,
                    request_id=request.request_id,
                    default_code=RuntimeErrorCode.STREAM_INTERRUPTED,
                ),
            )

    async def tokenize(self, text: str, model_id: str) -> TokenCount:
        return TokenCount(count=max(1, len(text.encode()) // 4), exact=False, source="vllm_byte_estimate")

    async def cancel(self, request_id: str) -> bool:
        task = self._tasks.get(request_id)
        if task is None:
            return False
        task.cancel()
        return True

    def get_capabilities(self, model_id: str | None = None) -> tuple[RuntimeCapability, ...]:
        return self._capabilities if self.configuration.enabled else ()

    async def get_resource_status(self) -> RuntimeResourceStatus:
        return RuntimeResourceStatus(
            runtime_id=self.runtime_id,
            status=self.status,
            active_model=self.configuration.model if self.status is RuntimeStatus.READY else None,
            max_concurrency=self.configuration.max_concurrency,
            max_queue_size=self.configuration.max_queue_size,
            can_accept=self.status is RuntimeStatus.READY,
            capabilities=self.get_capabilities(),
        )

    async def shutdown(self) -> None:
        self.status = RuntimeStatus.SHUTTING_DOWN
        for task in tuple(self._tasks.values()):
            task.cancel()
        self._tasks.clear()
        self.status = RuntimeStatus.STOPPED

    def _validate_url(self) -> None:
        if self.configuration.base_url is None:
            raise ValueError("vLLM URL is required when enabled")
        parsed = urlparse(str(self.configuration.base_url))
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("vLLM URL must use HTTP or HTTPS")

    def _url(self, path: str) -> str:
        return f"{str(self.configuration.base_url).rstrip('/')}{path}"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key.get_secret_value()}"} if self.api_key else {}

    async def _models_payload(self) -> Mapping[str, Any]:
        return await self.transport.request_json(
            "GET", self._url("/v1/models"), headers=self._headers(), timeout_seconds=5
        )

    @staticmethod
    def _payload(request: RuntimeGenerationRequest, *, stream: bool) -> dict[str, object]:
        messages = [message.model_dump() for message in request.messages]
        if request.system_prompt:
            messages.insert(0, {"role": "system", "content": request.system_prompt})
        if not messages:
            messages = [{"role": "user", "content": request.prompt or ""}]
        payload: dict[str, object] = {
            "model": request.model_id,
            "messages": messages,
            "temperature": request.temperature,
            "top_p": request.top_p,
            "max_tokens": request.max_tokens,
            "stop": list(request.stop_sequences),
            "stream": stream,
        }
        if request.response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _normalize(self, request: RuntimeGenerationRequest, payload: Mapping[str, Any]) -> RuntimeGenerationResult:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError("Malformed vLLM response")
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise ValueError("vLLM response has no message content")
        usage = payload.get("usage", {})
        usage = usage if isinstance(usage, dict) else {}
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            status="COMPLETED",
            generated_text=str(message["content"]),
            finish_reason=str(choice.get("finish_reason")) if choice.get("finish_reason") else None,
            prompt_tokens=int(usage["prompt_tokens"]) if isinstance(usage.get("prompt_tokens"), int) else None,
            completion_tokens=int(usage["completion_tokens"])
            if isinstance(usage.get("completion_tokens"), int)
            else None,
        )

    def _disabled(self, request: RuntimeGenerationRequest) -> RuntimeGenerationResult:
        error = RuntimeErrorMapper.map(
            RuntimeError("vLLM is disabled"),
            runtime_id=self.runtime_id,
            model_id=request.model_id,
            request_id=request.request_id,
            default_code=RuntimeErrorCode.RUNTIME_DISABLED,
        ).model_copy(update={"code": RuntimeErrorCode.RUNTIME_DISABLED, "fallback_allowed": True})
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            status="FAILED",
            fallback_requested=True,
            fallback_reason=RuntimeErrorCode.RUNTIME_DISABLED,
            error=error,
        )
