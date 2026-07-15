"""Lazy, allowlisted Hugging Face tokenizer and specialized-model utilities."""

import importlib
import importlib.util
import re
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

from pydantic import Field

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

_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)?$")


class TransformersConfiguration(RuntimeConfiguration):
    cache_directory: Path
    offline_mode: bool = False
    allow_remote_code: bool = False
    allowed_models: tuple[str, ...] = ()
    revisions: dict[str, str] = Field(default_factory=dict)
    worker_enabled: bool = False


class TransformersRuntimeProvider(RuntimeProvider):
    runtime_id = "transformers"
    _capabilities = (RuntimeCapability.TOKENIZATION,)

    def __init__(self, configuration: TransformersConfiguration) -> None:
        self.configuration = configuration
        self.status = RuntimeStatus.STOPPED if configuration.enabled else RuntimeStatus.DISABLED
        self._tokenizers: dict[str, Any] = {}

    async def initialize(self) -> RuntimeStatus:
        if not self.configuration.enabled:
            self.status = RuntimeStatus.DISABLED
        elif self.configuration.worker_enabled or self.configuration.allow_remote_code:
            self.status = RuntimeStatus.ERROR
        elif importlib.util.find_spec("transformers") is None:
            self.status = RuntimeStatus.UNAVAILABLE
        else:
            self.status = RuntimeStatus.READY
        return self.status

    async def health_check(self) -> RuntimeResourceStatus:
        await self.initialize()
        return await self.get_resource_status()

    async def list_models(self) -> tuple[RuntimeModelInfo, ...]:
        return tuple(
            RuntimeModelInfo(
                model_id=model_id,
                status=RuntimeModelStatus.READY if model_id in self._tokenizers else RuntimeModelStatus.UNLOADED,
                capabilities=self._capabilities,
                metadata={"revision": self.configuration.revisions.get(model_id)},
            )
            for model_id in self.configuration.allowed_models
        )

    async def get_model_info(self, model_id: str) -> RuntimeModelInfo:
        self._validate_model(model_id)
        return RuntimeModelInfo(
            model_id=model_id,
            status=RuntimeModelStatus.READY if model_id in self._tokenizers else RuntimeModelStatus.UNLOADED,
            capabilities=self._capabilities,
            metadata={"revision": self.configuration.revisions.get(model_id)},
        )

    async def load_model(self, model_id: str, options: Mapping[str, object] | None = None) -> RuntimeModelInfo:
        await self._tokenizer(model_id)
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.READY, capabilities=self._capabilities)

    async def unload_model(self, model_id: str) -> RuntimeModelInfo:
        self._tokenizers.pop(model_id, None)
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.UNLOADED, capabilities=self._capabilities)

    async def generate(self, request: RuntimeGenerationRequest) -> RuntimeGenerationResult:
        error = RuntimeErrorMapper.map(
            RuntimeError("Transformers general generation is not enabled"),
            runtime_id=self.runtime_id,
            model_id=request.model_id,
            request_id=request.request_id,
            default_code=RuntimeErrorCode.CAPABILITY_NOT_SUPPORTED,
        ).model_copy(update={"code": RuntimeErrorCode.CAPABILITY_NOT_SUPPORTED, "fallback_allowed": True})
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            status="FAILED",
            fallback_requested=True,
            fallback_reason=error.code,
            error=error,
        )

    async def generate_stream(self, request: RuntimeGenerationRequest) -> AsyncIterator[RuntimeStreamChunk]:
        result = await self.generate(request)
        yield RuntimeStreamChunk(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            sequence=0,
            done=True,
            error=result.error,
        )

    async def tokenize(self, text: str, model_id: str) -> TokenCount:
        try:
            tokenizer = await self._tokenizer(model_id)
            token_ids = tokenizer.encode(text, add_special_tokens=False)
            return TokenCount(count=len(token_ids), exact=True, source=f"transformers:{model_id}")
        except Exception as exc:
            if isinstance(exc, ValueError):
                raise
            return TokenCount(count=max(1, len(text.encode()) // 4), exact=False, source="byte_estimate")

    async def cancel(self, request_id: str) -> bool:
        return False

    def get_capabilities(self, model_id: str | None = None) -> tuple[RuntimeCapability, ...]:
        if model_id is not None:
            self._validate_model(model_id)
        return self._capabilities if self.configuration.enabled else ()

    async def get_resource_status(self) -> RuntimeResourceStatus:
        return RuntimeResourceStatus(
            runtime_id=self.runtime_id,
            status=self.status,
            max_concurrency=1,
            max_queue_size=self.configuration.max_queue_size,
            can_accept=self.status is RuntimeStatus.READY,
            capabilities=self.get_capabilities(),
        )

    async def shutdown(self) -> None:
        self.status = RuntimeStatus.SHUTTING_DOWN
        self._tokenizers.clear()
        self.status = RuntimeStatus.STOPPED

    async def _tokenizer(self, model_id: str) -> Any:
        self._validate_model(model_id)
        cached = self._tokenizers.get(model_id)
        if cached is not None:
            return cached
        if importlib.util.find_spec("transformers") is None:
            raise RuntimeError("Transformers dependency is not installed")
        module = importlib.import_module("transformers")
        tokenizer = module.AutoTokenizer.from_pretrained(
            model_id,
            cache_dir=str(self.configuration.cache_directory),
            local_files_only=self.configuration.offline_mode,
            revision=self.configuration.revisions.get(model_id),
            trust_remote_code=False,
        )
        self._tokenizers[model_id] = tokenizer
        return tokenizer

    def _validate_model(self, model_id: str) -> None:
        if not _MODEL_ID.fullmatch(model_id):
            raise ValueError("Invalid model identifier")
        if model_id not in self.configuration.allowed_models:
            raise ValueError("Model is not allowlisted")
        if self.configuration.allow_remote_code:
            raise ValueError("Remote model code is disabled by OMAI policy")
