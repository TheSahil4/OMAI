"""Application-scoped Stage 11 composition root."""

from functools import lru_cache

from app.backend.ai.adapters import HttpInferenceAdapter
from app.backend.core.config import settings
from app.backend.memory.adapters import ExistingRAGAdapter, Mem0Adapter, Neo4jGraphAdapter
from app.backend.memory.service import MemoryService
from app.backend.memory.sqlite_store import SQLiteMemoryStore


@lru_cache(maxsize=1)
def get_memory_service() -> MemoryService:
    embedding_adapter = HttpInferenceAdapter(
        settings.ai_embedding_service_url,
        timeout=settings.ai_request_timeout_seconds,
    )
    return MemoryService(
        Mem0Adapter(
            settings.memory_mem0_cache_directory,
            enabled=settings.memory_mem0_enabled,
            ollama_model=settings.memory_mem0_llm_model,
            ollama_base_url=settings.memory_mem0_ollama_base_url,
            embedding_url=settings.memory_mem0_embedding_url,
            embedding_model=settings.memory_mem0_embedding_model,
            embedding_dimension=settings.memory_mem0_embedding_dimension,
            request_timeout=settings.memory_mem0_request_timeout_seconds,
        ),
        Neo4jGraphAdapter(
            settings.memory_neo4j_uri,
            settings.memory_neo4j_username,
            settings.memory_neo4j_password.get_secret_value() if settings.memory_neo4j_password else None,
            settings.memory_neo4j_database,
        ),
        ExistingRAGAdapter(embedding_adapter, settings.ai_embedding_model),
        persistent_store=SQLiteMemoryStore(
            settings.memory_sqlite_path,
            max_records=settings.memory_sqlite_max_records,
        ),
        cache_limit=settings.memory_cache_limit,
        max_sync_attempts=settings.memory_mem0_max_sync_attempts,
    )
