"""Stage 8 model lifecycle and optional-service fallback tests."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any, cast

from app.backend.ai.model_manager import ModelManager, ModelRegistration
from app.backend.ai.schemas import InferenceMessage, InferenceRequest, ModelStatus
from app.backend.api import ai
from app.backend.runtime.contracts import (
    RuntimeCapability,
    RuntimeGenerationRequest,
    RuntimeModelBinding,
    RuntimeModelStatus,
    RuntimeResourceStatus,
    RuntimeStatus,
    RuntimeStreamChunk,
)


class OfflineAdapter:
    async def health(self) -> dict[str, object]:
        raise ConnectionError("offline")

    async def invoke(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        raise ConnectionError("offline")


def test_model_manager_prevents_incompatible_gpu_models() -> None:
    async def scenario() -> None:
        manager = ModelManager()
        manager.register(ModelRegistration("qwen", ("coding",)))
        manager.register(ModelRegistration("whisper-large", ("stt",)))
        await manager.load("qwen")
        await manager.mark_ready("qwen")
        try:
            await manager.load("whisper-large")
        except RuntimeError:
            pass
        else:
            raise AssertionError("incompatible heavy model load was allowed")
        assert manager.status("qwen").service_status is ModelStatus.READY

    asyncio.run(scenario())


def test_ai_health_normalizes_trusted_runtime_metrics() -> None:
    class HealthyManager:
        async def resource_status(self, runtime_id: str) -> RuntimeResourceStatus:
            return RuntimeResourceStatus(
                runtime_id=runtime_id,
                status=RuntimeStatus.READY,
                active_model="qwen",
                queue_depth=2,
                estimated_vram_pressure=0.7,
                recent_latency_ms=42,
                can_accept=True,
                capabilities=(RuntimeCapability.CODE_GENERATION,),
            )

    original = ai.get_runtime_manager
    ai.get_runtime_manager = cast(Any, lambda: HealthyManager())
    try:
        result = asyncio.run(ai.ai_health("local"))
    finally:
        ai.get_runtime_manager = original
    assert result.can_accept is True
    assert result.estimated_vram_pressure == 0.7
    assert result.queue_depth == 2


def test_ai_health_remains_operational_when_service_is_offline() -> None:
    class OfflineManager:
        async def resource_status(self, runtime_id: str) -> RuntimeResourceStatus:
            return RuntimeResourceStatus(runtime_id=runtime_id, status=RuntimeStatus.UNAVAILABLE, can_accept=False)

    original = ai.get_runtime_manager
    ai.get_runtime_manager = cast(Any, lambda: OfflineManager())
    try:
        result = asyncio.run(ai.ai_health("local"))
    finally:
        ai.get_runtime_manager = original
    assert result.service_status is ModelStatus.UNAVAILABLE
    assert result.can_accept is False


def test_chat_messages_are_validated_without_legacy_prompt() -> None:
    request = InferenceRequest(
        request_id="chat-request",
        messages=(
            InferenceMessage(role="user", content="Inspect the agent state"),
            InferenceMessage(role="assistant", content="Ready."),
        ),
    )
    assert request.prompt is None
    assert request.messages[0].role == "user"


def test_chat_stream_forwards_conversation_to_runtime_manager() -> None:
    captured: list[object] = []

    class StreamingManager:
        async def generate_stream(self, runtime_id: str, request: object) -> AsyncIterator[RuntimeStreamChunk]:
            captured.extend((runtime_id, request))
            yield RuntimeStreamChunk(
                request_id="chat-request",
                runtime="ollama",
                model_id="qwen",
                sequence=0,
                text="Runtime response",
                done=True,
                finish_reason="stop",
            )

    original = ai.get_runtime_manager
    ai.get_runtime_manager = cast(Any, lambda: StreamingManager())
    try:
        response = asyncio.run(
            ai.local_inference_stream(
                InferenceRequest(
                    request_id="chat-request",
                    messages=(InferenceMessage(role="user", content="Use Stage 9"),),
                )
            )
        )

        async def collect() -> bytes:
            chunks = [chunk async for chunk in response.body_iterator]
            return b"".join(chunks)

        payload = asyncio.run(collect())
    finally:
        ai.get_runtime_manager = original

    assert captured[0] == "ollama"
    runtime_request = cast(RuntimeGenerationRequest, captured[1])
    assert runtime_request.messages[0].content == "Use Stage 9"
    assert b'"text": "Runtime response"' in payload


def test_manual_runtime_initialization_uses_shared_manager() -> None:
    class ReadyManager:
        async def ensure_model_ready(self, runtime_id: str, model_id: str | None) -> RuntimeModelBinding:
            assert runtime_id == "ollama"
            assert model_id is None
            return RuntimeModelBinding(
                runtime_id="ollama",
                active_model="qwen2.5-coder:7b-instruct",
                status=RuntimeStatus.READY,
                provider_status=RuntimeStatus.READY,
                model_status=RuntimeModelStatus.READY,
                service_ready=True,
                model_ready=True,
                inference_ready=True,
            )

    original = ai.get_runtime_manager
    ai.get_runtime_manager = cast(Any, lambda: ReadyManager())
    try:
        result = asyncio.run(ai.ensure_runtime_ready("ollama", ai.RuntimeLoadRequest()))
    finally:
        ai.get_runtime_manager = original
    assert result["active_model"] == "qwen2.5-coder:7b-instruct"
    assert result["inference_ready"] is True
