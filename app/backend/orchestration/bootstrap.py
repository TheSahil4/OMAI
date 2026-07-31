"""Application-scoped Stage 10 composition root."""

from functools import lru_cache

from app.backend.memory.bootstrap import get_memory_service
from app.backend.orchestration.orchestrator import AgentOrchestrator
from app.backend.rag.bootstrap import get_rag_service
from app.backend.runtime.bootstrap import get_runtime_manager


@lru_cache(maxsize=1)
def get_agent_orchestrator() -> AgentOrchestrator:
    return AgentOrchestrator(
        get_runtime_manager(),
        memory_service=get_memory_service(),
        rag_service=get_rag_service(),
    )
