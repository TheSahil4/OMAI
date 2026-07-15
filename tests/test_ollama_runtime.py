"""Mocked Ollama provider behavior without model downloads."""

import asyncio

from app.backend.ai.model_manager import ModelManager, ModelRegistration
from app.backend.runtime.contracts import (
    RuntimeConfiguration,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeModelStatus,
    RuntimeStatus,
    RuntimeStreamChunk,
)
from app.backend.runtime.providers.ollama import OllamaRuntimeProvider
from tests.runtime_fakes import FakeTransport, SlowTransport

BASE = "http://127.0.0.1:11434"


def configuration(**updates: object) -> RuntimeConfiguration:
    values = {"runtime_id": "ollama", "enabled": True, "base_url": BASE, "model": "qwen", **updates}
    return RuntimeConfiguration.model_validate(values)


def request(request_id: str = "r1", **updates: object) -> RuntimeGenerationRequest:
    return RuntimeGenerationRequest.model_validate(
        {"request_id": request_id, "model_id": "qwen", "prompt": "write code", **updates}
    )


def available_transport() -> FakeTransport:
    return FakeTransport(
        {
            f"{BASE}/api/version": {"version": "0.9.0"},
            f"{BASE}/api/tags": {"models": [{"name": "qwen", "size": 4_000}]},
            f"{BASE}/api/generate": {
                "response": "hello",
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 2,
                "eval_count": 3,
                "total_duration": 1_000_000,
            },
        }
    )


def test_ollama_service_available_and_version_detected() -> None:
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=available_transport())
    assert asyncio.run(runtime.initialize()) is RuntimeStatus.DEGRADED
    assert runtime.version == "0.9.0"
    assert asyncio.run(runtime.get_resource_status()).inference_ready is False


def test_ollama_service_unavailable_does_not_raise() -> None:
    transport = FakeTransport({f"{BASE}/api/version": ConnectionError("not running")})
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
    assert asyncio.run(runtime.initialize()) is RuntimeStatus.UNAVAILABLE


def test_ollama_lists_available_model_and_missing_model() -> None:
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=available_transport())
    assert asyncio.run(runtime.get_model_info("qwen")).status is RuntimeModelStatus.UNLOADED
    missing = asyncio.run(runtime.get_model_info("missing:7b"))
    assert missing.status is RuntimeModelStatus.NOT_INSTALLED
    assert missing.model_id == "missing:7b"


def test_ollama_successful_generation_is_normalized_and_updates_lifecycle() -> None:
    manager = ModelManager()
    transport = available_transport()
    runtime = OllamaRuntimeProvider(configuration(), manager, transport=transport)
    runtime.status = RuntimeStatus.READY
    result = asyncio.run(runtime.generate(request()))
    assert result.status == "COMPLETED"
    assert result.generated_text == "hello"
    assert result.prompt_tokens == 2 and result.completion_tokens == 3
    assert runtime.active_model == "qwen"
    assert manager.status("qwen").loaded_model == "qwen"
    warmup = next(call for call in transport.calls if call[1].endswith("/api/generate"))
    assert warmup[2] is not None and warmup[2]["stream"] is False


def test_ollama_missing_model_returns_fallback_without_pull() -> None:
    transport = available_transport()
    transport.routes[f"{BASE}/api/tags"] = {"models": []}
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
    runtime.status = RuntimeStatus.READY
    result = asyncio.run(runtime.generate(request()))
    assert result.error is not None and result.error.code is RuntimeErrorCode.MODEL_NOT_INSTALLED
    assert result.model_id == "qwen" and result.fallback_requested
    assert all("pull" not in call[1] for call in transport.calls)


def test_ollama_stream_preserves_order_and_final_usage() -> None:
    transport = available_transport()
    transport.stream_items = [
        {"response": "a", "done": False},
        {"response": "b", "done": True, "done_reason": "stop", "eval_count": 2},
    ]
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
    runtime.status = RuntimeStatus.READY
    runtime.active_model = "qwen"

    async def collect() -> list[RuntimeStreamChunk]:
        return [chunk async for chunk in runtime.generate_stream(request(stream=True))]

    chunks = asyncio.run(collect())
    assert [chunk.text for chunk in chunks] == ["a", "b"]
    assert chunks[-1].completion_tokens == 2


def test_ollama_malformed_stream_returns_normalized_error() -> None:
    transport = available_transport()
    transport.stream_items = [{"unexpected": True}]
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
    runtime.status = RuntimeStatus.READY
    runtime.active_model = "qwen"

    async def collect() -> list[RuntimeStreamChunk]:
        return [chunk async for chunk in runtime.generate_stream(request(stream=True))]

    chunks = asyncio.run(collect())
    assert chunks[-1].error is not None


def test_ollama_timeout_is_normalized() -> None:
    transport = SlowTransport({f"{BASE}/api/tags": {"models": [{"name": "qwen"}]}})
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
    runtime.status = RuntimeStatus.READY
    runtime.active_model = "qwen"
    result = asyncio.run(runtime.generate(request(timeout_ms=100)))
    assert result.error is not None and result.error.code is RuntimeErrorCode.REQUEST_TIMEOUT


def test_ollama_cancellation_stops_active_request() -> None:
    async def scenario() -> None:
        transport = SlowTransport({f"{BASE}/api/tags": {"models": [{"name": "qwen"}]}})
        runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
        runtime.status = RuntimeStatus.READY
        runtime.active_model = "qwen"
        generation = asyncio.create_task(runtime.generate(request()))
        await asyncio.sleep(0)
        assert await runtime.cancel("r1")
        result = await generation
        assert result.error is not None and result.error.code is RuntimeErrorCode.REQUEST_CANCELLED

    asyncio.run(scenario())


def test_ollama_stream_connection_drop_is_normalized() -> None:
    transport = available_transport()
    transport.stream_items = [{"response": "partial", "done": False}, ConnectionError("drop")]
    runtime = OllamaRuntimeProvider(configuration(), ModelManager(), transport=transport)
    runtime.status = RuntimeStatus.READY
    runtime.active_model = "qwen"

    async def collect() -> list[RuntimeStreamChunk]:
        return [chunk async for chunk in runtime.generate_stream(request(stream=True))]

    chunks = asyncio.run(collect())
    assert chunks[-1].done and chunks[-1].error is not None
    assert chunks[-1].error.code is RuntimeErrorCode.STREAM_INTERRUPTED


def test_ollama_rejects_non_loopback_endpoint() -> None:
    try:
        OllamaRuntimeProvider(configuration(base_url="http://0.0.0.0:11434"), ModelManager(), transport=FakeTransport())
    except ValueError as exc:
        assert "loopback" in str(exc)
    else:
        raise AssertionError("public Ollama URL was accepted")


def test_ollama_shared_model_lifecycle_clears_idle_unload_state() -> None:
    async def scenario() -> None:
        manager = ModelManager()
        manager.register(ModelRegistration("qwen", ("TEXT_GENERATION",), idle_unload_seconds=None))
        runtime = OllamaRuntimeProvider(configuration(), manager, transport=available_transport())
        runtime.active_model = "qwen"
        await manager.unload("qwen")
        assert runtime.active_model is None

    asyncio.run(scenario())
