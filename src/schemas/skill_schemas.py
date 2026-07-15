from pydantic import Field, field_validator

from src.schemas.base_models import OMAIBaseModel


class ParameterDefinition(OMAIBaseModel):
    """Defines strict types and constraints for a single skill parameter."""

    type: str = Field(..., description="Data type of the parameter (e.g., string, integer, array).")
    description: str = Field(..., description="Semantic description of what the parameter does.")
    required: bool = Field(default=True, description="Whether this parameter is mandatory.")
    enum_values: list[str] = Field(default_factory=list, description="Allowed values if restricted to an enum.")


class SkillDefinition(OMAIBaseModel):
    """Validates the structure of a tool/skill registered within the AI OS."""

    skill_name: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_]+$")
    description: str = Field(
        ...,
        min_length=10,
        max_length=500,
        description="Clear description for the LLM to understand when to use the skill.",
    )
    parameters: dict[str, ParameterDefinition] = Field(
        default_factory=dict,
        description="Map of parameter names to their strict definitions.",
    )
    requires_human_approval: bool = Field(
        default=False,
        description="If True, execution halts until manual UI confirmation.",
    )

    @field_validator("skill_name")
    @classmethod
    def enforce_naming_convention(cls, v: str) -> str:
        """Ensure skill names are lowercase and underscore-based."""
        if not v.islower():
            raise ValueError("Skill names must be strictly lowercase with underscores.")
        return v
