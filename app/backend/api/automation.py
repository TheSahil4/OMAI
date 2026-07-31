from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Never

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.backend.automation.bootstrap import get_automation_service
from app.backend.automation.contracts import (
    ActionPlan,
    AutomationError,
    AutomationHealth,
    ConfirmationGrant,
    ConfirmationRequest,
    ExecuteRequest,
    ExecutionRecord,
    PlanRequest,
    WatchRequest,
)

router = APIRouter(prefix="/api/v1/automation", tags=["automation"])


def require_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(status_code=403, detail="Automation APIs are local-only.")


LocalOnly = Annotated[None, Depends(require_local)]


def _raise(exc: AutomationError) -> Never:
    status = 409 if exc.code.value.startswith("CONFIRMATION") else 400
    if exc.code.value == "AUTOMATION_DISABLED":
        status = 503
    raise HTTPException(status_code=status, detail={"code": exc.code.value, "message": str(exc)}) from exc


@router.get("/health", response_model=AutomationHealth)
async def health(_: LocalOnly) -> AutomationHealth:
    return await asyncio.to_thread(get_automation_service().health)


@router.get("/capabilities")
async def capabilities(_: LocalOnly) -> dict[str, object]:
    return get_automation_service().capabilities()


@router.post("/plan", response_model=ActionPlan)
async def plan(request: PlanRequest, _: LocalOnly) -> ActionPlan:
    try:
        return get_automation_service().plan(request)
    except AutomationError as exc:
        _raise(exc)


@router.post("/confirm", response_model=ConfirmationGrant)
async def confirm(request: ConfirmationRequest, _: LocalOnly) -> ConfirmationGrant:
    try:
        return get_automation_service().confirm(request.plan_id, request.action_id)
    except AutomationError as exc:
        _raise(exc)


@router.post("/execute", response_model=ExecutionRecord)
async def execute(request: ExecuteRequest, _: LocalOnly) -> ExecutionRecord:
    try:
        return await get_automation_service().execute(request.plan_id, request.confirmations)
    except AutomationError as exc:
        _raise(exc)


@router.post("/cancel")
async def cancel(_: LocalOnly) -> dict[str, bool]:
    return {"cancelled": await get_automation_service().executor.cancel()}


@router.post("/pause")
async def pause(_: LocalOnly) -> dict[str, bool]:
    return {"paused": await get_automation_service().executor.pause()}


@router.post("/resume")
async def resume(_: LocalOnly) -> dict[str, bool]:
    return {"resumed": await get_automation_service().executor.resume()}


@router.post("/emergency-stop")
async def emergency_stop(_: LocalOnly) -> dict[str, bool]:
    return {"cancelled": await get_automation_service().executor.emergency_stop()}


@router.get("/executions")
async def executions(_: LocalOnly) -> list[ExecutionRecord]:
    return get_automation_service().executor.recent()


@router.get("/executions/{execution_id}", response_model=ExecutionRecord)
async def execution(execution_id: str, _: LocalOnly) -> ExecutionRecord:
    record = get_automation_service().executor.get_execution(execution_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Execution not found.")
    return record


async def _events(request: Request) -> AsyncIterator[bytes]:
    executor = get_automation_service().executor
    queue = executor.subscribe()
    try:
        yield b'event: connected\ndata: {"status":"ready"}\n\n'
        while not await request.is_disconnected():
            try:
                payload = await asyncio.wait_for(queue.get(), timeout=15)
                event = str(payload.get("event", "automation"))
                yield f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n".encode()
            except TimeoutError:
                yield b": keepalive\n\n"
    finally:
        executor.unsubscribe(queue)


@router.get("/events")
async def events(request: Request, _: LocalOnly) -> StreamingResponse:
    return StreamingResponse(_events(request), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/windows")
async def windows(_: LocalOnly) -> list[dict[str, object]]:
    try:
        return await asyncio.to_thread(get_automation_service().executor.windows.enumerate)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Window control is unavailable.") from exc


@router.get("/watchers")
async def watchers(_: LocalOnly) -> list[dict[str, object]]:
    return get_automation_service().executor.watchers.list()


@router.post("/watchers")
async def start_watcher(request: WatchRequest, _: LocalOnly) -> dict[str, object]:
    try:
        watcher = await asyncio.to_thread(
            get_automation_service().executor.watchers.start,
            request.path,
            request.recursive,
        )
        return {"watcher_id": watcher.watcher_id, "path": str(watcher.path), "recursive": watcher.recursive}
    except AutomationError as exc:
        _raise(exc)


@router.delete("/watchers/{watcher_id}")
async def stop_watcher(watcher_id: str, _: LocalOnly) -> dict[str, bool]:
    return {"stopped": await asyncio.to_thread(get_automation_service().executor.watchers.stop, watcher_id)}
