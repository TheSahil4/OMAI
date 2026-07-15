"""Unified contract, registry, and error mapping tests."""

from urllib.error import HTTPError

import pytest

from app.backend.ai.model_manager import ModelManager
from app.backend.runtime.contracts import (
    RuntimeCapability,
    RuntimeConfiguration,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeStatus,
)
from app.backend.runtime.errors import RuntimeErrorMapper
from app.backend.runtime.providers.ollama import OllamaRuntimeProvider
from app.backend.runtime.registry import RuntimeRegistry
from tests.runtime_fakes import FakeTransport


def provider() -> OllamaRuntimeProvider:
    return OllamaRuntimeProvider(
        RuntimeConfiguration(runtime_id="ollama", enabled=True, base_url="http://127.0.0.1:11434"),
        ModelManager(),
        transport=FakeTransport(),
    )


def test_registry_rejects_duplicate_runtime_ids() -> None:
    registry = RuntimeRegistry()
    registry.register(provider())
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(provider())


def test_registry_capability_lookup_and_model_mapping() -> None:
    registry = RuntimeRegistry()
    runtime = provider()
    registry.register(runtime, priority=1)
    registry.map_model("model-a", "ollama")
    assert registry.runtime_for_model("model-a") is runtime
    assert registry.find_capability(RuntimeCapability.STREAMING) == (runtime,)


def test_registry_tracks_state_transition() -> None:
    registry = RuntimeRegistry()
    registry.register(provider())
    registry.set_state("ollama", RuntimeStatus.READY)
    assert registry.state("ollama") is RuntimeStatus.READY


def test_generation_contract_rejects_empty_input() -> None:
    with pytest.raises(ValueError):
        RuntimeGenerationRequest(request_id="r", model_id="m")


def test_error_mapper_normalizes_connection_and_hides_diagnostic() -> None:
    error = RuntimeErrorMapper.map(ConnectionError("private host path"), runtime_id="ollama", request_id="r")
    assert error.code is RuntimeErrorCode.CONNECTION_FAILED
    assert error.retryable and error.fallback_allowed
    assert "internal_diagnostic" not in error.model_dump()


def test_error_mapper_normalizes_authentication() -> None:
    source = HTTPError("https://runtime", 401, "denied", {}, None)
    error = RuntimeErrorMapper.map(source, runtime_id="vllm")
    assert error.code is RuntimeErrorCode.AUTHENTICATION_FAILED
