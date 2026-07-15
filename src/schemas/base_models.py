from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class OMAIBaseModel(BaseModel):
    """Base model for all OMAI Pydantic schemas."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_default=True,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


class OMAITrackedModel(OMAIBaseModel):
    """Base model for entities that require unique tracking and timestamps."""

    id: UUID = Field(default_factory=uuid4, description="Unique identifier for the record.")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="UTC timestamp of creation.",
    )
