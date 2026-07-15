"""Stage 8 model lifecycle and optional-service fallback tests."""

import asyncio
from typing import Any, cast

from app.backend.ai.model_manager import ModelManager, ModelRegistration
from app.backend.ai.schemas import ModelStatus
from app.backend.api import ai


class OfflineAdapter:
    async def health(self) -> dict[str, object]:
        raise ConnectionError("offline")

    async def invoke(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        raise ConnectionError("offline")


class HealthyAdapter:
    async def health(self) -> dict[str, object]:
        return {
            "service_status": "READY",
            "loaded_model": "qwen",
            "queue_depth": 2,
            "estimated_vram_pressure": 0.7,
            "recent_latency_ms": 42,
            "can_accept": True,
            "capabilities": ["coding"],
        }

    async def invoke(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        return {"status": "ok"}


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
    original = ai.get_adapters
    ai.get_adapters = cast(Any, lambda **_: {"local": HealthyAdapter()})
    try:
        result = asyncio.run(ai.ai_health("local"))
    finally:
        ai.get_adapters = original
    assert result.can_accept is True
    assert result.estimated_vram_pressure == 0.7
    assert result.queue_depth == 2


def test_ai_health_remains_operational_when_service_is_offline() -> None:
    original = ai.get_adapters
    ai.get_adapters = cast(Any, lambda **_: {"local": OfflineAdapter()})
    try:
        result = asyncio.run(ai.ai_health("local"))
    finally:
        ai.get_adapters = original
    assert result.service_status is ModelStatus.UNAVAILABLE
    assert result.can_accept is False
