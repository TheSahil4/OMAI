"""Persistent WebSocket transport for task events and token updates."""

import asyncio
import contextlib
import logging
import secrets
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, ConfigDict

from app.backend.core.config import settings
from app.backend.network.events import RedisEventBus, TaskEvent

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/events", tags=["events"])


class ClientMessage(BaseModel):
    """Validated control message received from a WebSocket client."""

    model_config = ConfigDict(extra="forbid")
    action: str


def _authorized(api_key: str | None) -> bool:
    configured = settings.network_api_key
    if configured is None:
        return settings.environment != "production"
    return api_key is not None and secrets.compare_digest(api_key, configured.get_secret_value())


@router.websocket("/tasks/{task_id}")
async def task_events_socket(
    websocket: WebSocket,
    task_id: str,
    api_key: str | None = Query(default=None),
) -> None:
    """Stream task status, token usage, and output over one persistent socket."""
    if not _authorized(api_key):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    await websocket.accept()
    bus = RedisEventBus.from_settings()
    event_stream = bus.subscribe(task_id)
    logger.info("WebSocket connected", extra={"task_id": task_id})
    try:
        await _serve_connection(websocket, event_stream)
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected", extra={"task_id": task_id})
    except Exception:
        logger.exception("WebSocket event stream failed", extra={"task_id": task_id})
        with contextlib.suppress(RuntimeError):
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
    finally:
        # Gracefully close resources even when initialization or disconnect
        # handling completed only partially.
        with contextlib.suppress(Exception):
            if "event_stream" in locals() and event_stream:
                await event_stream.aclose()

        with contextlib.suppress(Exception):
            if "bus" in locals() and bus:
                await bus.close()


async def _serve_connection(websocket: WebSocket, events: AsyncIterator[TaskEvent]) -> None:
    event_iterator = events.__aiter__()
    receive_task = asyncio.create_task(websocket.receive_json())
    event_task = asyncio.create_task(_next_event(event_iterator))
    heartbeat_task = asyncio.create_task(asyncio.sleep(settings.websocket_heartbeat_seconds))
    try:
        while True:
            tasks = {receive_task, event_task, heartbeat_task}
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

            if receive_task in done:
                message = ClientMessage.model_validate(receive_task.result())
                if message.action == "ping":
                    await websocket.send_json({"type": "pong"})
                else:
                    await websocket.send_json({"type": "error", "detail": "Unsupported action"})
                receive_task = asyncio.create_task(websocket.receive_json())

            if event_task in done:
                event = event_task.result()
                await websocket.send_text(event.model_dump_json())
                event_task = asyncio.create_task(_next_event(event_iterator))

            if heartbeat_task in done:
                await websocket.send_json({"type": "heartbeat"})
                heartbeat_task = asyncio.create_task(asyncio.sleep(settings.websocket_heartbeat_seconds))
    finally:
        pending = {receive_task, event_task, heartbeat_task}
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _next_event(events: AsyncIterator[TaskEvent]) -> TaskEvent:
    return await anext(events)
