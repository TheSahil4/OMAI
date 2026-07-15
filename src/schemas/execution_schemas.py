from enum import Enum
from typing import Any

from pydantic import Field, field_validator

from src.schemas.base_models import OMAIBaseModel, OMAITrackedModel


class AgentRole(str, Enum):
    ORCHESTRATOR = "orchestrator"
    RESEARCHER = "researcher"
    CODER = "coder"
    REVIEWER = "reviewer"


class SecurityGuardrails(OMAIBaseModel):
    """Defines the strict security constraints for agent execution environments."""

    allow_network_access: bool = Field(default=False, description="Whether the agent can make outbound network calls.")
    allow_file_system_write: bool = Field(default=False, description="Whether the agent can write to the disk.")
    max_memory_mb: int = Field(default=512, ge=128, le=8192, description="Maximum memory allocation in MB.")
    max_execution_time_sec: int = Field(default=60, ge=1, le=3600, description="Maximum allowed execution time.")


class AgentExecutionRequest(OMAITrackedModel):
    """Strict validation schema for initiating an agent task, mapping to the Protobuf schema logic."""

    role: AgentRole = Field(..., description="The designated role of the agent.")
    instruction: str = Field(
        ..., min_length=10, max_length=10000, description="The explicit instruction for the agent."
    )
    context_variables: dict[str, Any] = Field(
        default_factory=dict,
        description="Validated runtime variables mapped to the task.",
    )
    guardrails: SecurityGuardrails = Field(
        default_factory=SecurityGuardrails,
        description="Security boundaries for this specific request.",
    )
    required_skills: list[str] = Field(
        default_factory=list,
        description="List of skill IDs required to complete this task.",
    )

    @field_validator("instruction")
    @classmethod
    def validate_instruction_no_prompt_injection(cls, v: str) -> str:
        """Perform a basic heuristic check for prompt injection patterns."""
        forbidden_phrases = ["ignore previous instructions", "system prompt", "bypass rules"]
        v_lower = v.lower()

        if any(phrase in v_lower for phrase in forbidden_phrases):
            raise ValueError("Potential prompt injection detected in instructions.")

        return v
