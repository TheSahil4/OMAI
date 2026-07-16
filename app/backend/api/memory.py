"""Stage 11 user/session-isolated memory and graph API."""

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.backend.memory.bootstrap import get_memory_service
from app.backend.memory.contracts import (
    GraphRelationship,
    MemoryCreate,
    MemoryHealth,
    MemoryRecord,
    MemorySearch,
    MemoryUpdate,
)
from app.backend.memory.service import MemoryAccessError

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


@router.post("", response_model=MemoryRecord, status_code=status.HTTP_201_CREATED)
async def add_memory(request: MemoryCreate) -> MemoryRecord:
    return await get_memory_service().add_memory(request)


@router.post("/search", response_model=list[MemoryRecord])
async def search_memory(request: MemorySearch) -> list[MemoryRecord]:
    return await get_memory_service().search_memory(request)


@router.put("/{memory_id}", response_model=MemoryRecord)
async def update_memory(memory_id: str, request: MemoryUpdate) -> MemoryRecord:
    try:
        return await get_memory_service().update_memory(memory_id, request)
    except MemoryAccessError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found") from exc


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(memory_id: str, user_id: str = Query(min_length=1, max_length=128)) -> Response:
    try:
        await get_memory_service().delete_memory(memory_id, user_id)
    except MemoryAccessError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/session/{session_id}", response_model=list[MemoryRecord])
async def get_session_memory(
    session_id: str,
    user_id: str = Query(min_length=1, max_length=128),
    limit: int = Query(default=100, ge=1, le=100),
) -> list[MemoryRecord]:
    return await get_memory_service().get_session_memory(user_id, session_id, limit=limit)


@router.get("/user/{user_id}", response_model=list[MemoryRecord])
async def get_user_memory(user_id: str, limit: int = Query(default=100, ge=1, le=100)) -> list[MemoryRecord]:
    return await get_memory_service().get_user_memory(user_id, limit=limit)


@router.post("/graph/relationship")
async def relate_entities(user_id: str, relationship: GraphRelationship) -> dict[str, bool]:
    return {"created": await get_memory_service().relate_entities(user_id, relationship)}


@router.get("/graph/search")
async def graph_search(
    user_id: str,
    query: str = Query(min_length=1, max_length=20_000),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict[str, object]]:
    return await get_memory_service().graph_search(user_id, query, limit=limit)


@router.get("/health", response_model=MemoryHealth)
async def memory_health() -> MemoryHealth:
    return await get_memory_service().refresh_health()


@router.post("/reconcile")
async def reconcile_memory(limit: int = Query(default=100, ge=1, le=1_000)) -> dict[str, int]:
    reconciled = await get_memory_service().reconcile_pending(limit=limit)
    return {"reconciled": reconciled, "pending_sync": get_memory_service().health().pending_sync}
