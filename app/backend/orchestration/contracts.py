"""Typed contracts shared by Stage 10 orchestration components."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field


class OrchestrationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrchestrationStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    DEGRADED = "DEGRADED"


class AgentRole(StrEnum):
    COORDINATOR = "coordinator"
    PLANNER = "planner"
    RESEARCH = "research"
    CODING = "coding"
    MEMORY = "memory"
    TOOL_EXECUTION = "tool_execution"


class OrchestrationRequest(OrchestrationModel):
    request_id: str = Field(min_length=1, max_length=128)
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=200_000)
    provider: Literal["local", "cloud"] = "local"
    complexity: Literal["auto", "simple", "complex"] = "auto"
    execution_profile: Literal["full", "bounded_live"] = "full"
    timeout_ms: int = Field(default=120_000, ge=1_000, le=600_000)
    max_steps: int = Field(default=8, ge=1, le=32)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_tokens_per_call: int = Field(default=1_024, ge=32, le=2_048)
    privacy_classification: Literal["PUBLIC", "PRIVATE", "RESTRICTED"] = "PRIVATE"
    preferred_role: AgentRole | None = None


class AgentOutput(OrchestrationModel):
    role: AgentRole
    content: str
    runtime_id: str
    model_id: str
    attempt: int = Field(ge=1)
    duration_ms: float = Field(ge=0)


class OrchestrationResult(OrchestrationModel):
    request_id: str
    status: OrchestrationStatus
    output: str | None = None
    execution_path: tuple[AgentRole, ...] = ()
    agent_outputs: tuple[AgentOutput, ...] = ()
    error_code: str | None = None
    checkpoint_id: str | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AgentGraphState(TypedDict):
    request: OrchestrationRequest
    runtime_id: str
    model_id: str
    is_complex: bool
    outputs: dict[str, AgentOutput]
    path: list[str]
    final_output: str
    failed: bool
    error_code: str
