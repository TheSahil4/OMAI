"""Typed Stage 12 ingestion and retrieval contracts."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class RAGModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IngestionStatus(StrEnum):
    PENDING = "PENDING"
    PARSING = "PARSING"
    CHUNKING = "CHUNKING"
    EMBEDDING = "EMBEDDING"
    INDEXING = "INDEXING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    SKIPPED_DUPLICATE = "SKIPPED_DUPLICATE"


class DocumentRecord(RAGModel):
    document_id: str
    source: str
    user_id: str
    session_id: str | None = None
    workspace_id: str = "default"
    filename: str
    mime_type: str
    checksum: str
    indexing_checksum: str
    version: int = Field(default=1, ge=1)
    size: int = Field(ge=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    indexed_at: datetime | None = None
    status: IngestionStatus = IngestionStatus.PENDING
    parser: str | None = None
    chunk_count: int = Field(default=0, ge=0)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    error: str | None = None


class DocumentChunk(RAGModel):
    chunk_id: str
    document_id: str
    index: int = Field(ge=0)
    content: str
    character_count: int = Field(ge=1)
    estimated_token_count: int = Field(ge=1)
    section: str | None = None
    checksum: str
    metadata: dict[str, str | int | float | bool | None]


class RAGSearchRequest(RAGModel):
    query: str = Field(min_length=1, max_length=20_000)
    user_id: str = Field(min_length=1, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    workspace_id: str = Field(default="default", min_length=1, max_length=128)
    limit: int = Field(default=8, ge=1, le=50)
    document_ids: tuple[str, ...] = ()
    rerank: bool = False


class RAGResult(RAGModel):
    document_id: str
    chunk_id: str
    content: str
    similarity_score: float
    reranker_score: float | None = None
    filename: str
    source: str
    section: str | None = None
    metadata: dict[str, str | int | float | bool | None]


class RAGHealth(RAGModel):
    rag_service: str
    qdrant: str
    embeddings: str
    vector_dimension: int
    ingestion_queue: str
    indexed_documents: int
    indexed_chunks: int
    failed_jobs: int
    pending_jobs: int
