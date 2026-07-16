"""Typed Stage 11 memory contracts."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class MemoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemoryType(StrEnum):
    SESSION = "session"
    SEMANTIC = "semantic"
    EPISODIC = "episodic"
    PREFERENCE = "preference"
    TASK = "task"


class MemoryStatus(StrEnum):
    INITIALIZING = "INITIALIZING"
    READY = "READY"
    DEGRADED = "DEGRADED"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


class MemoryRecord(MemoryModel):
    memory_id: str = Field(min_length=1, max_length=128)
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    memory_type: MemoryType
    content: str = Field(min_length=1, max_length=100_000)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    pending_sync: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None


class MemoryCreate(MemoryModel):
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    memory_type: MemoryType
    content: str = Field(min_length=1, max_length=100_000)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    entities: tuple[str, ...] = Field(default=(), max_length=64)
    expires_at: datetime | None = None


class MemorySearch(MemoryModel):
    user_id: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=20_000)
    session_id: str | None = Field(default=None, max_length=128)
    memory_types: tuple[MemoryType, ...] = ()
    limit: int = Field(default=10, ge=1, le=100)


class MemoryUpdate(MemoryModel):
    user_id: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=100_000)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class GraphRelationship(MemoryModel):
    source: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=256)
    relationship: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class MemoryHealth(MemoryModel):
    status: MemoryStatus
    memory_service: MemoryStatus
    mem0: MemoryStatus
    neo4j: MemoryStatus
    embeddings: MemoryStatus
    persistent_fallback: MemoryStatus
    mem0_available: bool
    neo4j_available: bool
    rag_available: bool
    cached_records: int = Field(ge=0)
    pending_sync: int = Field(ge=0)
