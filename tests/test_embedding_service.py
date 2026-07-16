"""Embedding service lifecycle and vector validation tests without model downloads."""

import asyncio
from typing import Any

import pytest

from app.backend.embedding.main import EmbeddingState, LocalEmbeddingRuntime


class FakeModel:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors

    def encode(self, texts: list[str], **_: object) -> list[list[float]]:
        return self.vectors[: len(texts)]


def test_embedding_runtime_becomes_ready_after_valid_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        runtime = LocalEmbeddingRuntime()
        monkeypatch.setattr(runtime, "_load_model", lambda: FakeModel([[0.25, 0.75]]))
        await runtime.ensure_ready()
        assert runtime.health()["status"] == EmbeddingState.READY.value
        assert runtime.health()["dimension"] == 2
        assert await runtime.embed(["test"]) == [[0.25, 0.75]]

    asyncio.run(scenario())


def test_invalid_embedding_vector_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        runtime = LocalEmbeddingRuntime()
        monkeypatch.setattr(runtime, "_load_model", lambda: FakeModel([[float("nan")]]))
        with pytest.raises(RuntimeError, match="unavailable"):
            await runtime.ensure_ready()
        assert runtime.health()["status"] == EmbeddingState.DEGRADED.value

    asyncio.run(scenario())


def test_missing_embedding_dependency_degrades_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        runtime = LocalEmbeddingRuntime()

        def unavailable() -> Any:
            raise ModuleNotFoundError("sentence_transformers")

        monkeypatch.setattr(runtime, "_load_model", unavailable)
        with pytest.raises(RuntimeError, match="unavailable"):
            await runtime.ensure_ready()
        assert runtime.health()["can_accept"] is False

    asyncio.run(scenario())
