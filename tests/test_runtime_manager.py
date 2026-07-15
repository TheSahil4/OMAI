"""Runtime manager, health monitor, and Stage 8 integration tests."""

import asyncio
from typing import Any, cast

from app.backend.ai.model_manager import ModelManager
from app.backend.api import ai
from app.backend.runtime.contracts import (
    RuntimeCapability,
    RuntimeConfiguration,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeResourceStatus,
    RuntimeStatus,
    RuntimeStreamChunk,
)
from app.backend.runtime.health import RuntimeHealthMonitor
from app.backend.runtime.manager import RuntimeManager
from app.backend.runtime.providers.ollama import OllamaRuntimeProvider
from app.backend.runtime.providers.transformers import TransformersConfiguration, TransformersRuntimeProvider
from app.backend.runtime.providers.vllm import VLLMRuntimeProvider
from app.backend.runtime.registry import RuntimeRegistry
from app.backend.runtime.runtime_queue import RuntimeRequestQueue
from tests.runtime_fakes import FakeTransport

BASE = "http://127.0.0.1:11434"


def request(request_id: str = "r1", **updates: object) -> RuntimeGenerationRequest:
    return RuntimeGenerationRequest.model_validate(
        {"request_id": request_id, "model_id": "qwen", "prompt": "code", **updates}
    )


def manager_fixture() -> tuple[RuntimeManager, ModelManager, FakeTransport]:
    transport = FakeTransport(
        {
            f"{BASE}/api/version": {"version": "test"},
            f"{BASE}/api/tags": {"models": [{"name": "qwen"}]},
            f"{BASE}/api/generate": {"response": "ok", "done": True},
        }
    )
    models = ModelManager()
    ollama = OllamaRuntimeProvider(
        RuntimeConfiguration(runtime_id="ollama", enabled=True, base_url=BASE, model="qwen"),
        models,
        transport=transport,
    )
    registry = RuntimeRegistry()
    registry.register(ollama)
    monitor = RuntimeHealthMonitor(registry, interval_seconds=60)
    manager = RuntimeManager(registry, monitor)
    manager.register_queue("ollama", RuntimeRequestQueue(max_concurrency=1, max_queue_size=2))
    return manager, models, transport


def test_runtime_manager_initializes_providers_independently() -> None:
    async def scenario() -> None:
        manager, _, _ = manager_fixture()
        disabled = VLLMRuntimeProvider(RuntimeConfiguration(runtime_id="vllm", enabled=False))
        manager.registry.register(disabled, enabled=False)
        manager.register_queue("vllm", RuntimeRequestQueue())
        results = await manager.initialize()
        assert results["ollama"] is RuntimeStatus.DEGRADED
        assert results["vllm"] is RuntimeStatus.DISABLED
        unloaded = await manager.resource_status("ollama")
        assert unloaded.service_ready and not unloaded.model_ready and not unloaded.inference_ready
        binding = await manager.ensure_model_ready()
        resource = await manager.resource_status("ollama")
        assert binding.active_model == "qwen"
        assert resource.active_model == "qwen"
        assert resource.service_ready and resource.model_ready and resource.inference_ready
        assert manager.registry.active_model("ollama") == "qwen"
        await manager.shutdown()

    asyncio.run(scenario())


def test_concurrent_first_requests_share_one_model_activation() -> None:
    async def scenario() -> None:
        manager, _, transport = manager_fixture()
        await manager.initialize()
        first, second = await asyncio.gather(manager.ensure_model_ready(), manager.ensure_model_ready())
        warmups = [call for call in transport.calls if call[1].endswith("/api/generate")]
        assert first == second
        assert len(warmups) == 1
        await manager.shutdown()

    asyncio.run(scenario())


def test_runtime_manager_executes_hybrid_router_local_selection_with_ollama() -> None:
    async def scenario() -> None:
        manager, models, _ = manager_fixture()
        await manager.initialize()
        result = await manager.dispatch("ollama", request())
        assert result.generated_text == "ok" and result.runtime == "ollama"
        assert models.status("qwen").loaded_model == "qwen"
        await manager.shutdown()

    asyncio.run(scenario())


def test_runtime_manager_recovers_stale_registry_state_before_execution() -> None:
    manager, _, _ = manager_fixture()
    manager.registry.set_state("ollama", RuntimeStatus.UNAVAILABLE)
    result = asyncio.run(manager.dispatch("ollama", request()))
    assert result.status == "COMPLETED"
    assert manager.registry.state("ollama") is RuntimeStatus.READY


def test_runtime_manager_rejects_unsupported_capability() -> None:
    manager, _, _ = manager_fixture()
    manager.registry.set_state("ollama", RuntimeStatus.READY)
    result = asyncio.run(
        manager.dispatch("ollama", request(), required_capability=RuntimeCapability.AUDIO_TRANSCRIPTION)
    )
    assert result.error is not None and result.error.code is RuntimeErrorCode.CAPABILITY_NOT_SUPPORTED


def test_runtime_manager_prevents_recursive_fallback_and_duplicate_execution() -> None:
    async def scenario() -> None:
        manager, _, _ = manager_fixture()
        manager.registry.set_state("ollama", RuntimeStatus.READY)
        cast(OllamaRuntimeProvider, manager.registry.get("ollama")).status = RuntimeStatus.READY
        recursive = await manager.dispatch("ollama", request(attempted_runtimes=["ollama"]))
        assert recursive.error is not None and recursive.error.code is RuntimeErrorCode.REQUEST_REJECTED
        first = await manager.dispatch("ollama", request("same"))
        second = await manager.dispatch("ollama", request("same"))
        assert first.status == "COMPLETED"
        assert second.error is not None and second.error.code is RuntimeErrorCode.QUEUE_FULL

    asyncio.run(scenario())


def test_resource_status_exposes_queue_metrics_to_stage8() -> None:
    manager, _, _ = manager_fixture()
    manager.registry.set_state("ollama", RuntimeStatus.READY)
    resource = asyncio.run(manager.resource_status("ollama"))
    assert resource.max_concurrency == 1 and resource.max_queue_size == 2


def test_health_monitor_emits_only_state_transitions() -> None:
    async def scenario() -> None:
        manager, _, _ = manager_fixture()
        transitions: list[str] = []
        manager.health_monitor.subscribe(lambda runtime_id, record: transitions.append(f"{runtime_id}:{record.status}"))
        provider = manager.registry.get("ollama")
        await manager.health_monitor.check_once(provider)
        await manager.health_monitor.check_once(provider)
        assert transitions == ["ollama:DEGRADED"]

    asyncio.run(scenario())


def test_health_check_preserves_verified_model_binding() -> None:
    async def scenario() -> None:
        manager, _, _ = manager_fixture()
        await manager.initialize()
        await manager.ensure_model_ready()
        provider = manager.registry.get("ollama")
        await manager.health_monitor.check_once(provider)
        assert manager.registry.active_model("ollama") == "qwen"
        resource = await manager.resource_status("ollama")
        assert resource.inference_ready and resource.active_model == "qwen"
        await manager.shutdown()

    asyncio.run(scenario())


def test_model_load_failure_is_reported_before_stream_starts() -> None:
    async def scenario() -> None:
        manager, _, transport = manager_fixture()
        transport.routes[f"{BASE}/api/generate"] = RuntimeError("load failed")
        await manager.initialize()
        chunks = [chunk async for chunk in manager.generate_stream("ollama", request(stream=True))]
        assert len(chunks) == 1
        assert chunks[0].error is not None
        assert chunks[0].error.code is RuntimeErrorCode.MODEL_LOAD_FAILED
        assert chunks[0].error.code is not RuntimeErrorCode.STREAM_INTERRUPTED
        assert not any(call[1].endswith("/api/chat") for call in transport.calls)
        await manager.shutdown()

    asyncio.run(scenario())


def test_duplicate_stream_request_returns_without_deadlock() -> None:
    async def scenario() -> None:
        manager, _, _ = manager_fixture()
        await manager.initialize()
        await manager.ensure_model_ready()
        first = [chunk async for chunk in manager.generate_stream("ollama", request("duplicate", stream=True))]
        assert first == []

        async def collect_duplicate() -> list[RuntimeStreamChunk]:
            return [chunk async for chunk in manager.generate_stream("ollama", request("duplicate", stream=True))]

        second = await asyncio.wait_for(collect_duplicate(), timeout=1)
        assert len(second) == 1
        error = second[0].error
        assert error is not None and error.code is RuntimeErrorCode.QUEUE_FULL
        await manager.shutdown()

    asyncio.run(scenario())


def test_all_optional_runtimes_unavailable_does_not_break_initialization() -> None:
    async def scenario() -> None:
        registry = RuntimeRegistry()
        offline = OllamaRuntimeProvider(
            RuntimeConfiguration(runtime_id="ollama", enabled=True, base_url=BASE),
            ModelManager(),
            transport=FakeTransport({f"{BASE}/api/version": ConnectionError("missing")}),
        )
        vllm = VLLMRuntimeProvider(RuntimeConfiguration(runtime_id="vllm", enabled=False))
        transformers = TransformersRuntimeProvider(
            TransformersConfiguration(
                runtime_id="transformers", enabled=True, cache_directory=".cache/test", allowed_models=[]
            )
        )
        registry.register(offline)
        registry.register(vllm, enabled=False)
        registry.register(transformers)
        monitor = RuntimeHealthMonitor(registry, interval_seconds=60)
        manager = RuntimeManager(registry, monitor)
        for runtime_id in ("ollama", "vllm", "transformers"):
            manager.register_queue(runtime_id, RuntimeRequestQueue())
        states = await manager.initialize()
        assert states["ollama"] is RuntimeStatus.UNAVAILABLE
        assert states["vllm"] is RuntimeStatus.DISABLED
        assert states["transformers"] in {RuntimeStatus.UNAVAILABLE, RuntimeStatus.READY}
        await manager.shutdown()

    asyncio.run(scenario())


def test_stream_rejects_missing_model_before_provider_stream_starts() -> None:
    async def scenario() -> None:
        manager, _, transport = manager_fixture()
        transport.routes[f"{BASE}/api/tags"] = {"models": []}
        await manager.initialize()
        chunks = [chunk async for chunk in manager.generate_stream("ollama", request(stream=True))]
        assert len(chunks) == 1
        assert chunks[0].error is not None
        assert chunks[0].error.code is RuntimeErrorCode.MODEL_NOT_INSTALLED
        assert not any(call[1].endswith("/api/chat") for call in transport.calls)
        await manager.shutdown()

    asyncio.run(scenario())


def test_stage8_local_health_maps_runtime_resource_status() -> None:
    class FakeManager:
        async def resource_status(self, runtime_id: str) -> RuntimeResourceStatus:
            return RuntimeResourceStatus(
                runtime_id=runtime_id,
                status=RuntimeStatus.READY,
                active_model="qwen",
                queue_depth=1,
                can_accept=True,
                capabilities=(RuntimeCapability.TEXT_GENERATION, RuntimeCapability.CODE_GENERATION),
            )

    original = ai.get_runtime_manager
    ai.get_runtime_manager = cast(Any, lambda: FakeManager())
    try:
        result = asyncio.run(ai.ai_health("local"))
    finally:
        ai.get_runtime_manager = original
    assert result.can_accept and result.loaded_model == "qwen"
    assert result.capabilities == ("inference", "coding")


def test_stage8_cloud_route_is_not_sent_to_ollama() -> None:
    calls: list[str] = []

    async def invoke(service: str, path: str, payload: object) -> dict[str, str]:
        calls.append(service)
        return {"output": "cloud"}

    original = ai._invoke
    ai._invoke = cast(Any, invoke)
    try:
        response = asyncio.run(ai.inference("cloud", ai.InferenceRequest(request_id="c1", prompt="hello")))
    finally:
        ai._invoke = original
    assert response["output"] == "cloud"
    assert calls == ["cloud"]


def test_runtime_manager_graceful_shutdown() -> None:
    async def scenario() -> None:
        manager, _, _ = manager_fixture()
        await manager.initialize()
        await manager.shutdown()
        provider = cast(OllamaRuntimeProvider, manager.registry.get("ollama"))
        assert provider.status is RuntimeStatus.STOPPED

    asyncio.run(scenario())
