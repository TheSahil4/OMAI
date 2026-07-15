"""Lazy Transformers isolation tests with fake modules only."""

import asyncio
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest

from app.backend.runtime.contracts import RuntimeStatus
from app.backend.runtime.providers.transformers import TransformersConfiguration, TransformersRuntimeProvider


class FakeTokenizer:
    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        return list(range(len(text.split())))


class FakeAutoTokenizer:
    calls: list[tuple[str, dict[str, object]]] = []

    @classmethod
    def from_pretrained(cls, model_id: str, **options: object) -> FakeTokenizer:
        cls.calls.append((model_id, options))
        return FakeTokenizer()


class FakeTransformers:
    AutoTokenizer = FakeAutoTokenizer


def configuration(**updates: object) -> TransformersConfiguration:
    return TransformersConfiguration.model_validate(
        {
            "runtime_id": "transformers",
            "enabled": True,
            "cache_directory": Path(".cache/test-transformers"),
            "allowed_models": ["org/tokenizer"],
            "revisions": {"org/tokenizer": "abc123"},
            **updates,
        }
    )


def test_transformers_dependency_unavailable_is_graceful() -> None:
    runtime = TransformersRuntimeProvider(configuration())
    with patch("importlib.util.find_spec", return_value=None):
        assert asyncio.run(runtime.initialize()) is RuntimeStatus.UNAVAILABLE


def test_transformers_tokenizer_available_and_cached() -> None:
    FakeAutoTokenizer.calls.clear()
    runtime = TransformersRuntimeProvider(configuration())
    with (
        patch("importlib.util.find_spec", return_value=object()),
        patch("importlib.import_module", return_value=cast(Any, FakeTransformers)),
    ):
        first = asyncio.run(runtime.tokenize("one two", "org/tokenizer"))
        second = asyncio.run(runtime.tokenize("three", "org/tokenizer"))
    assert first.exact and first.count == 2 and second.count == 1
    assert len(FakeAutoTokenizer.calls) == 1


def test_transformers_offline_revision_and_remote_code_policy() -> None:
    FakeAutoTokenizer.calls.clear()
    runtime = TransformersRuntimeProvider(configuration(offline_mode=True))
    with (
        patch("importlib.util.find_spec", return_value=object()),
        patch("importlib.import_module", return_value=cast(Any, FakeTransformers)),
    ):
        asyncio.run(runtime.tokenize("text", "org/tokenizer"))
    options = FakeAutoTokenizer.calls[0][1]
    assert options["local_files_only"] is True
    assert options["revision"] == "abc123"
    assert options["trust_remote_code"] is False


def test_transformers_rejects_disallowed_or_invalid_model() -> None:
    runtime = TransformersRuntimeProvider(configuration())
    with pytest.raises(ValueError, match="allowlisted"):
        asyncio.run(runtime.tokenize("text", "other/model"))
    with pytest.raises(ValueError, match="Invalid"):
        asyncio.run(runtime.tokenize("text", "../escape"))


def test_transformers_missing_tokenizer_returns_labelled_estimate() -> None:
    runtime = TransformersRuntimeProvider(configuration())
    with (
        patch("importlib.util.find_spec", return_value=object()),
        patch("importlib.import_module", side_effect=ImportError),
    ):
        count = asyncio.run(runtime.tokenize("some text", "org/tokenizer"))
    assert count.exact is False and count.source == "byte_estimate"


def test_transformers_worker_startup_failure_is_isolated() -> None:
    runtime = TransformersRuntimeProvider(configuration(worker_enabled=True))
    assert asyncio.run(runtime.initialize()) is RuntimeStatus.ERROR


def test_transformers_shutdown_clears_cache() -> None:
    runtime = TransformersRuntimeProvider(configuration())
    runtime._tokenizers["org/tokenizer"] = FakeTokenizer()  # noqa: SLF001
    asyncio.run(runtime.shutdown())
    assert runtime.status is RuntimeStatus.STOPPED
    assert runtime._tokenizers == {}  # noqa: SLF001
