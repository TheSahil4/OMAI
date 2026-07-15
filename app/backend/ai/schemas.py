"""Validated contracts for AI service adapters."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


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


class InferenceRequest(StrictModel):
    request_id: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=200_000)
    model: str | None = Field(default=None, max_length=128)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    idempotent: bool = True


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
