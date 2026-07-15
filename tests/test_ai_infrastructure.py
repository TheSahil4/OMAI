"""Stage 8 model lifecycle and optional-service fallback tests."""

import asyncio
from typing import Any, cast

from app.backend.ai.model_manager import ModelManager, ModelRegistration
from app.backend.ai.schemas import ModelStatus
from app.backend.api import ai
from app.backend.runtime.contracts import RuntimeCapability, RuntimeResourceStatus, RuntimeStatus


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
