"""Provider-neutral runtime contracts used by Stage 8 and Stage 9."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, PrivateAttr, model_validator


class RuntimeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RuntimeStatus(StrEnum):
    UNAVAILABLE = "UNAVAILABLE"
    DISABLED = "DISABLED"
    INITIALIZING = "INITIALIZING"
    READY = "READY"
    DEGRADED = "DEGRADED"
    BUSY = "BUSY"
    ERROR = "ERROR"
    SHUTTING_DOWN = "SHUTTING_DOWN"
    STOPPED = "STOPPED"


class RuntimeModelStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    NOT_INSTALLED = "NOT_INSTALLED"
    UNLOADED = "UNLOADED"
    LOADING = "LOADING"
    READY = "READY"
    BUSY = "BUSY"
    UNLOADING = "UNLOADING"
    ERROR = "ERROR"


class RuntimeCapability(StrEnum):
    TEXT_GENERATION = "TEXT_GENERATION"
    STREAMING = "STREAMING"
    CODE_GENERATION = "CODE_GENERATION"
    TOOL_CALLING = "TOOL_CALLING"
    JSON_OUTPUT = "JSON_OUTPUT"
    TOKENIZATION = "TOKENIZATION"
    EMBEDDINGS = "EMBEDDINGS"
    RERANKING = "RERANKING"
    VISION = "VISION"
    AUDIO_TRANSCRIPTION = "AUDIO_TRANSCRIPTION"
    TEXT_TO_SPEECH = "TEXT_TO_SPEECH"
    MODEL_LOADING = "MODEL_LOADING"
    MODEL_UNLOADING = "MODEL_UNLOADING"


class RuntimeErrorCode(StrEnum):
    RUNTIME_DISABLED = "RUNTIME_DISABLED"
    RUNTIME_UNAVAILABLE = "RUNTIME_UNAVAILABLE"
    RUNTIME_INITIALIZATION_FAILED = "RUNTIME_INITIALIZATION_FAILED"
    MODEL_NOT_INSTALLED = "MODEL_NOT_INSTALLED"
    MODEL_LOAD_FAILED = "MODEL_LOAD_FAILED"
    MODEL_UNLOAD_FAILED = "MODEL_UNLOAD_FAILED"
    MODEL_NOT_SUPPORTED = "MODEL_NOT_SUPPORTED"
    CAPABILITY_NOT_SUPPORTED = "CAPABILITY_NOT_SUPPORTED"
    REQUEST_REJECTED = "REQUEST_REJECTED"
    QUEUE_FULL = "QUEUE_FULL"
    QUEUE_TIMEOUT = "QUEUE_TIMEOUT"
    REQUEST_TIMEOUT = "REQUEST_TIMEOUT"
    REQUEST_CANCELLED = "REQUEST_CANCELLED"
    STREAM_INTERRUPTED = "STREAM_INTERRUPTED"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    CONNECTION_FAILED = "CONNECTION_FAILED"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    RATE_LIMITED = "RATE_LIMITED"
    RESOURCE_EXHAUSTED = "RESOURCE_EXHAUSTED"
    CONFIGURATION_INVALID = "CONFIGURATION_INVALID"
    DEPENDENCY_MISSING = "DEPENDENCY_MISSING"
    INTERNAL_RUNTIME_ERROR = "INTERNAL_RUNTIME_ERROR"


class QueueState(StrEnum):
    ACCEPTED = "ACCEPTED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class PrivacyClassification(StrEnum):
    PUBLIC = "PUBLIC"
    PRIVATE = "PRIVATE"
    RESTRICTED = "RESTRICTED"


class RuntimeMessage(RuntimeModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1, max_length=200_000)


class RuntimeGenerationRequest(RuntimeModel):
    request_id: str = Field(min_length=1, max_length=128)
    model_id: str = Field(min_length=1, max_length=256)
    messages: tuple[RuntimeMessage, ...] = ()
    prompt: str | None = Field(default=None, max_length=200_000)
    system_prompt: str | None = Field(default=None, max_length=50_000)
    temperature: float = Field(default=0.2, ge=0, le=2)
    top_p: float = Field(default=0.95, gt=0, le=1)
    max_tokens: int = Field(default=1024, ge=1, le=8192)
    stop_sequences: tuple[str, ...] = Field(default=(), max_length=16)
    tools: tuple[dict[str, Any], ...] = Field(default=(), max_length=32)
    response_format: Literal["text", "json"] = "text"
    stream: bool = False
    timeout_ms: int = Field(default=45_000, ge=100, le=600_000)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE
    idempotent: bool = True
    fallback_depth: int = Field(default=0, ge=0, le=3)
    attempted_runtimes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def require_input(self) -> "RuntimeGenerationRequest":
        if not self.prompt and not self.messages:
            raise ValueError("prompt or messages is required")
        return self


class RuntimeErrorInfo(RuntimeModel):
    code: RuntimeErrorCode
    user_message: str
    internal_diagnostic: str = Field(exclude=True)
    runtime_id: str
    model_id: str | None = None
    request_id: str | None = None
    retryable: bool = False
    fallback_allowed: bool = False
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    _original_cause: BaseException | None = PrivateAttr(default=None)

    def with_cause(self, cause: BaseException) -> "RuntimeErrorInfo":
        object.__setattr__(self, "_original_cause", cause)
        return self


class RuntimeGenerationResult(RuntimeModel):
    request_id: str
    runtime: str
    model_id: str
    status: Literal["COMPLETED", "FAILED", "CANCELLED", "DEGRADED"]
    generated_text: str | None = None
    finish_reason: str | None = None
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_duration_ms: float | None = Field(default=None, ge=0)
    queue_duration_ms: float | None = Field(default=None, ge=0)
    load_duration_ms: float | None = Field(default=None, ge=0)
    fallback_requested: bool = False
    fallback_reason: str | None = None
    error: RuntimeErrorInfo | None = None
    provider_metadata: dict[str, Any] | None = None


class RuntimeStreamChunk(RuntimeModel):
    request_id: str
    runtime: str
    model_id: str
    sequence: int = Field(ge=0)
    text: str = ""
    done: bool = False
    finish_reason: str | None = None
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_duration_ms: float | None = Field(default=None, ge=0)
    error: RuntimeErrorInfo | None = None


class RuntimeModelInfo(RuntimeModel):
    model_id: str
    status: RuntimeModelStatus
    size_bytes: int | None = Field(default=None, ge=0)
    capabilities: tuple[RuntimeCapability, ...] = ()
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class TokenCount(RuntimeModel):
    count: int = Field(ge=0)
    exact: bool
    source: str


class RuntimeResourceStatus(RuntimeModel):
    runtime_id: str
    status: RuntimeStatus
    active_model: str | None = None
    queue_depth: int = Field(default=0, ge=0)
    max_queue_size: int = Field(default=0, ge=0)
    max_concurrency: int = Field(default=1, ge=1)
    can_accept: bool = False
    service_ready: bool = False
    model_ready: bool = False
    inference_ready: bool = False
    provider_status: RuntimeStatus | None = None
    model_status: RuntimeModelStatus = RuntimeModelStatus.UNKNOWN
    estimated_vram_pressure: float | None = Field(default=None, ge=0, le=1)
    recent_latency_ms: float | None = Field(default=None, ge=0)
    capabilities: tuple[RuntimeCapability, ...] = ()


class RuntimeModelBinding(RuntimeModel):
    runtime_id: str
    active_model: str
    status: RuntimeStatus
    provider_status: RuntimeStatus
    model_status: RuntimeModelStatus
    service_ready: bool
    model_ready: bool
    inference_ready: bool


class RuntimeConfiguration(RuntimeModel):
    runtime_id: str
    enabled: bool
    base_url: HttpUrl | None = None
    model: str | None = None
    request_timeout_ms: int = Field(default=45_000, ge=100)
    model_load_timeout_ms: int = Field(default=120_000, ge=100)
    max_concurrency: int = Field(default=1, ge=1, le=32)
    max_queue_size: int = Field(default=8, ge=0, le=1_000)
    queue_timeout_ms: int = Field(default=30_000, ge=100)
    idle_unload_ms: int = Field(default=300_000, ge=0)


class RuntimeProvider(ABC):
    runtime_id: str

    @abstractmethod
    async def initialize(self) -> RuntimeStatus: ...

    @abstractmethod
    async def health_check(self) -> RuntimeResourceStatus: ...

    @abstractmethod
    async def list_models(self) -> tuple[RuntimeModelInfo, ...]: ...

    @abstractmethod
    async def get_model_info(self, model_id: str) -> RuntimeModelInfo: ...

    @abstractmethod
    async def load_model(self, model_id: str, options: Mapping[str, object] | None = None) -> RuntimeModelInfo: ...

    @abstractmethod
    async def unload_model(self, model_id: str) -> RuntimeModelInfo: ...

    @abstractmethod
    async def generate(self, request: RuntimeGenerationRequest) -> RuntimeGenerationResult: ...

    @abstractmethod
    def generate_stream(self, request: RuntimeGenerationRequest) -> AsyncIterator[RuntimeStreamChunk]: ...

    @abstractmethod
    async def tokenize(self, text: str, model_id: str) -> TokenCount: ...

    @abstractmethod
    async def cancel(self, request_id: str) -> bool: ...

    @abstractmethod
    def get_capabilities(self, model_id: str | None = None) -> tuple[RuntimeCapability, ...]: ...

    @abstractmethod
    async def get_resource_status(self) -> RuntimeResourceStatus: ...

    @abstractmethod
    async def shutdown(self) -> None: ...
