"""Validated prompt registry and execution contracts."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PromptModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrivacyClass(StrEnum):
    PUBLIC = "PUBLIC"
    PRIVATE = "PRIVATE"
    RESTRICTED = "RESTRICTED"


class RetryPolicy(PromptModel):
    attempts: int = Field(default=1, ge=0, le=5)
    correction_attempts: int = Field(default=1, ge=0, le=3)


class PromptDefinition(PromptModel):
    prompt_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    version: int = Field(ge=1)
    purpose: str = Field(min_length=1, max_length=1_000)
    template: str = Field(min_length=1, max_length=50_000)
    required_variables: tuple[str, ...] = ()
    optional_variables: tuple[str, ...] = ()
    output_schema_reference: str | None = None
    allowed_agents: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    token_budget: int = Field(default=1_024, ge=1, le=8_192)
    timeout_ms: int = Field(default=45_000, ge=100, le=600_000)
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    privacy_classification: PrivacyClass = PrivacyClass.PRIVATE
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    checksum: str = ""
    active: bool = False


class ExecutionPolicy(PromptModel):
    max_prompt_characters: int = Field(default=50_000, ge=1)
    max_context_characters: int = Field(default=25_000, ge=1)
    max_output_tokens: int = Field(default=2_048, ge=1, le=8_192)
    temperature: float = Field(default=0.2, ge=0, le=1.5)
    timeout_ms: int = Field(default=45_000, ge=100, le=600_000)
    retry_count: int = Field(default=1, ge=0, le=5)
    allowed_runtimes: tuple[str, ...] = ("ollama",)
    allowed_tools: tuple[str, ...] = ()
    privacy_mode: PrivacyClass = PrivacyClass.PRIVATE
    local_only: bool = True
    schema_required: bool = False
    side_effect_classification: str = "READ_ONLY"


class PromptTrace(PromptModel):
    request_id: str
    prompt_id: str
    prompt_version: int
    agent: str
    runtime: str
    model: str
    success: bool
    latency_ms: float = Field(ge=0)
    retries: int = Field(default=0, ge=0)
    validation_failures: int = Field(default=0, ge=0)
    fallback_used: bool = False
    schema_success: bool = True
    cancelled: bool = False
    estimated_tokens: int = Field(default=0, ge=0)
    error_code: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PromptHealth(PromptModel):
    prompt_service: str
    prompt_registry: str
    schema_validation: str
    observability: str
    prompt_count: int
    trace_count: int


class VersionComparison(PromptModel):
    prompt_id: str
    left_version: int
    right_version: int
    changed_fields: dict[str, tuple[Any, Any]]
