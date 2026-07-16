"""Stage 10 orchestration API using the shared LangGraph orchestrator."""

from fastapi import APIRouter, HTTPException, status

from app.backend.core.config import settings
from app.backend.orchestration.bootstrap import get_agent_orchestrator
from app.backend.orchestration.contracts import OrchestrationRequest, OrchestrationResult

router = APIRouter(prefix="/api/v1/orchestration", tags=["orchestration"])


@router.post("/execute", response_model=OrchestrationResult)
async def execute(request: OrchestrationRequest) -> OrchestrationResult:
    if not settings.orchestration_enabled:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Orchestration is disabled")
    return await get_agent_orchestrator().execute(request)


@router.post("/{request_id}/cancel")
async def cancel(request_id: str) -> dict[str, bool]:
    return {"cancelled": await get_agent_orchestrator().cancel(request_id)}


@router.get("/health")
async def health() -> dict[str, object]:
    return await get_agent_orchestrator().health()
