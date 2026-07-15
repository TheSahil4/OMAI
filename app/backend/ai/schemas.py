"""Validated contracts for AI service adapters."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelStatus(StrEnum):
    UNAVAILABLE = "UNAVAILABLE"
    UNLOADED = "UNLOADED"
    LOADING = "LOADING"
    READY = "READY"
    BUSY = "BUSY"
    DEGRADED = "DEGRADED"
    ERROR = "ERROR"
    UNLOADING = "UNLOADING"


class ResourceStatus(StrictModel):
    service_status: ModelStatus
    loaded_model: str | None = None
    queue_depth: int = Field(default=0, ge=0)
    estimated_vram_pressure: float | None = Field(default=None, ge=0, le=1)
    recent_latency_ms: float | None = Field(default=None, ge=0)
    can_accept: bool = False
    service_ready: bool = False
    model_ready: bool = False
    inference_ready: bool = False
    provider_status: str | None = None
    model_status: str = "UNKNOWN"
    capabilities: tuple[str, ...] = ()


class TextRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=200_000)
    model: str | None = Field(default=None, max_length=128)


class AudioRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    audio_base64: str = Field(min_length=1, max_length=1_400_000)
    content_type: Literal["audio/webm", "audio/wav", "audio/ogg"]
    model: str | None = Field(default=None, max_length=128)


class BatchEmbeddingRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    texts: list[str] = Field(min_length=1, max_length=64)
    model: str | None = Field(default=None, max_length=128)


class EmbeddingResponse(StrictModel):
    request_id: str
    vectors: list[list[float]]
    model: str


class InferenceMessage(StrictModel):
    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=200_000)


class InferenceRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    prompt: str | None = Field(default=None, max_length=200_000)
    messages: tuple[InferenceMessage, ...] = Field(default=(), max_length=100)
    model: str | None = Field(default=None, max_length=128)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    idempotent: bool = True
    system_prompt: str | None = Field(default=None, max_length=50_000)
    temperature: float = Field(default=0.2, ge=0, le=2)
    top_p: float = Field(default=0.95, gt=0, le=1)
    stop_sequences: tuple[str, ...] = Field(default=(), max_length=16)
    tools: tuple[dict[str, Any], ...] = Field(default=(), max_length=32)
    response_format: Literal["text", "json"] = "text"
    stream: bool = False
    timeout_ms: int | None = Field(default=None, ge=100, le=600_000)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    privacy_classification: Literal["PUBLIC", "PRIVATE", "RESTRICTED"] = "PRIVATE"
    fallback_depth: int = Field(default=0, ge=0, le=3)
    attempted_runtimes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def require_input(self) -> "InferenceRequest":
        if not self.prompt and not self.messages:
            raise ValueError("prompt or messages is required")
        return self


class RuntimeLoadRequest(StrictModel):
    model_id: str | None = Field(default=None, min_length=1, max_length=128)


class InferenceResponse(StrictModel):
    request_id: str
    provider: Literal["local", "cloud"]
    output: str
    model: str


class RerankDocument(StrictModel):
    id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=100_000)
    retrieval_score: float


class RerankRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=20_000)
    documents: list[RerankDocument] = Field(min_length=1, max_length=100)
    model: str | None = Field(default=None, max_length=128)


class RerankResult(StrictModel):
    id: str
    reranker_score: float


class AdapterPayload(StrictModel):
    data: dict[str, Any]
