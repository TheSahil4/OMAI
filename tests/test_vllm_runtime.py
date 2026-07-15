"""Optional remote vLLM adapter tests."""

import asyncio

from pydantic import SecretStr

from app.backend.runtime.contracts import (
    RuntimeConfiguration,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeStatus,
)
from app.backend.runtime.providers.vllm import VLLMRuntimeProvider
from tests.runtime_fakes import FakeTransport, SlowTransport

BASE = "https://vllm.example"


def configuration(enabled: bool = True) -> RuntimeConfiguration:
    return RuntimeConfiguration(runtime_id="vllm", enabled=enabled, base_url=BASE if enabled else None, model="remote")


def request(**updates: object) -> RuntimeGenerationRequest:
    return RuntimeGenerationRequest.model_validate(
        {"request_id": "r1", "model_id": "remote", "prompt": "hello", **updates}
    )


def transport() -> FakeTransport:
    return FakeTransport(
        {
            f"{BASE}/v1/models": {"data": [{"id": "remote"}]},
            f"{BASE}/v1/chat/completions": {
                "choices": [{"message": {"content": "answer"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
            },
        }
    )


def test_vllm_disabled_returns_without_network_call() -> None:
    fake = FakeTransport()
    runtime = VLLMRuntimeProvider(configuration(False), transport=fake)
    assert asyncio.run(runtime.initialize()) is RuntimeStatus.DISABLED
    result = asyncio.run(runtime.generate(request()))
    assert result.error is not None and result.error.code is RuntimeErrorCode.RUNTIME_DISABLED
    assert fake.calls == []


def test_vllm_configured_health_and_model_discovery() -> None:
    runtime = VLLMRuntimeProvider(configuration(), transport=transport())
    assert asyncio.run(runtime.initialize()) is RuntimeStatus.READY
    assert asyncio.run(runtime.list_models())[0].model_id == "remote"


def test_vllm_authentication_header_is_backend_only() -> None:
    fake = transport()
    runtime = VLLMRuntimeProvider(configuration(), api_key=SecretStr("secret-value"), transport=fake)
    asyncio.run(runtime.list_models())
    assert fake.calls[0][3] == {"Authorization": "Bearer secret-value"}


def test_vllm_successful_generation_is_normalized() -> None:
    runtime = VLLMRuntimeProvider(configuration(), transport=transport())
    runtime.status = RuntimeStatus.READY
    result = asyncio.run(runtime.generate(request()))
    assert result.generated_text == "answer" and result.prompt_tokens == 2


def test_vllm_streaming_maps_openai_chunks() -> None:
    fake = transport()
    fake.stream_items = [
        {"choices": [{"delta": {"content": "a"}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "b"}, "finish_reason": "stop"}]},
    ]
    runtime = VLLMRuntimeProvider(configuration(), transport=fake)

    async def collect() -> list[object]:
        return [chunk async for chunk in runtime.generate_stream(request(stream=True))]

    chunks = asyncio.run(collect())
    assert [chunk.text for chunk in chunks] == ["a", "b"]  # type: ignore[attr-defined]


def test_vllm_malformed_response_is_normalized() -> None:
    fake = transport()
    fake.routes[f"{BASE}/v1/chat/completions"] = {"unexpected": True}
    runtime = VLLMRuntimeProvider(configuration(), transport=fake)
    result = asyncio.run(runtime.generate(request()))
    assert result.status == "FAILED" and result.error is not None


def test_vllm_malformed_stream_is_normalized() -> None:
    fake = transport()
    fake.stream_items = [{"unexpected": True}]
    runtime = VLLMRuntimeProvider(configuration(), transport=fake)

    async def collect() -> list[object]:
        return [chunk async for chunk in runtime.generate_stream(request(stream=True))]

    chunks = asyncio.run(collect())
    assert chunks[-1].error is not None  # type: ignore[union-attr]


def test_vllm_server_unavailable_does_not_affect_other_runtimes() -> None:
    fake = FakeTransport({f"{BASE}/v1/models": ConnectionError("offline")})
    runtime = VLLMRuntimeProvider(configuration(), transport=fake)
    assert asyncio.run(runtime.initialize()) is RuntimeStatus.UNAVAILABLE


def test_vllm_timeout_and_cancellation() -> None:
    async def scenario() -> None:
        runtime = VLLMRuntimeProvider(configuration(), transport=SlowTransport())
        generation = asyncio.create_task(runtime.generate(request(timeout_ms=100)))
        await asyncio.sleep(0)
        assert await runtime.cancel("r1")
        result = await generation
        assert result.error is not None and result.error.code is RuntimeErrorCode.REQUEST_CANCELLED

    asyncio.run(scenario())


def test_vllm_timeout_is_normalized() -> None:
    runtime = VLLMRuntimeProvider(configuration(), transport=SlowTransport())
    result = asyncio.run(runtime.generate(request(timeout_ms=100)))
    assert result.error is not None and result.error.code is RuntimeErrorCode.REQUEST_TIMEOUT
