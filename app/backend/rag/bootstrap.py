"""Application-scoped Stage 12 composition root."""

from functools import lru_cache

from app.backend.ai.adapters import HttpInferenceAdapter
from app.backend.core.config import settings
from app.backend.memory.adapters import ExistingRAGAdapter
from app.backend.rag.ingestion import (
    DocumentChunker,
    DocumentIngestionService,
    EmbeddingBatchClient,
    RAGStateStore,
)
from app.backend.rag.service import RAGService
from app.backend.rag.vector_store import QdrantVectorStore


@lru_cache(maxsize=1)
def get_rag_service() -> RAGService:
    vector_store = QdrantVectorStore(
        settings.rag_qdrant_url, settings.rag_collection_name, settings.rag_vector_dimension
    )
    embedding_adapter = ExistingRAGAdapter(
        HttpInferenceAdapter(settings.ai_embedding_service_url, timeout=settings.rag_embedding_timeout_seconds),
        settings.embedding_model_id,
    )
    embeddings = EmbeddingBatchClient(
        embedding_adapter,
        settings.rag_vector_dimension,
        settings.rag_embedding_batch_size,
        settings.rag_embedding_max_retries,
    )
    state = RAGStateStore(settings.rag_state_path)
    ingestion = DocumentIngestionService(
        vector_store,
        embeddings,
        state,
        DocumentChunker(settings.rag_chunk_size, settings.rag_chunk_overlap, settings.rag_min_chunk_size),
        settings.parsed_rag_approved_roots,
        settings.rag_max_file_bytes,
        settings.rag_ingestion_queue_size,
        settings.rag_ingestion_workers,
    )
    return RAGService(vector_store, embeddings, ingestion, state, settings.rag_max_context_characters)
