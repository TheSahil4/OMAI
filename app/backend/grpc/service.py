"""Concrete asynchronous gRPC orchestration service."""

import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any, cast

import grpc  # type: ignore[import-untyped]

from app.backend.network.events import EventType, RedisEventBus, TaskEvent
from app.backend.worker.tasks import execute_agent_request
from src import agent_messaging_pb2 as messages
from src import agent_messaging_pb2_grpc as services

logger = logging.getLogger(__name__)


class AgentExecutionService(services.AgentExecutionServiceServicer):
    """Validate, enqueue, and stream micro-agent work over gRPC."""

    async def ExecuteTask(  # noqa: N802
        self,
        request: messages.AgentTaskRequest,
        context: grpc.aio.ServicerContext,
    ) -> messages.AgentTaskResponse:
        if not request.task_id or not request.instruction:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "task_id and instruction are required")

        payload = {
            "task_id": request.task_id,
            "agent_type": request.agent_type,
            "instruction": request.instruction,
            "serialized_input": request.serialized_input.hex(),
            "timeout_seconds": request.timeout_seconds,
            "priority": request.priority,
        }
        try:
            result = execute_agent_request.delay(payload)
            bus = RedisEventBus.from_settings()
            try:
                await bus.publish(
                    TaskEvent(
                        task_id=request.task_id,
                        event_type=EventType.STATUS,
                        payload=json.dumps({"state": "accepted", "celery_task_id": str(result.id)}),
                    )
                )
            finally:
                await bus.close()
        except Exception as exc:
            logger.exception("Failed to enqueue agent task", extra={"task_id": request.task_id})
            await context.abort(grpc.StatusCode.UNAVAILABLE, "task queue is unavailable")
            raise RuntimeError("unreachable") from exc

        return messages.AgentTaskResponse(
            task_id=request.task_id,
            context=request.context,
            status=messages.AgentTaskResponse.STATUS_ACCEPTED,
            serialized_output=json.dumps({"celery_task_id": str(result.id)}).encode(),
        )

    async def ReportHeartbeat(  # noqa: N802
        self,
        request: messages.AgentHeartbeat,
        context: grpc.aio.ServicerContext,
    ) -> messages.HeartbeatAcknowledgement:
        if not request.agent_id:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "agent_id is required")
        logger.debug("Agent heartbeat received", extra={"agent_id": request.agent_id})
        return messages.HeartbeatAcknowledgement(
            agent_id=request.agent_id,
            accepted=True,
            timestamp=time.time_ns() // 1_000_000,
        )

    async def StreamTaskEvents(  # noqa: N802
        self,
        request: messages.TaskEventRequest,
        context: grpc.aio.ServicerContext,
    ) -> AsyncIterator[messages.TaskEvent]:
        if not request.task_id:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "task_id is required")
        bus = RedisEventBus.from_settings()
        sequence = 0
        try:
            async for event in bus.subscribe(request.task_id):
                sequence += 1
                yield messages.TaskEvent(
                    task_id=event.task_id,
                    event_type=cast(Any, _protobuf_event_type(event.event_type)),
                    sequence=event.sequence or sequence,
                    timestamp=int(event.timestamp.timestamp() * 1000),
                    payload=event.payload.encode(),
                    tokens_consumed=event.tokens_consumed,
                )
                if event.event_type in {EventType.COMPLETED, EventType.ERROR}:
                    return
        finally:
            await bus.close()


def _protobuf_event_type(event_type: EventType) -> int:
    return int(
        {
            EventType.STATUS: messages.TaskEvent.EVENT_TYPE_STATUS,
            EventType.TOKEN_USAGE: messages.TaskEvent.EVENT_TYPE_TOKEN_USAGE,
            EventType.OUTPUT: messages.TaskEvent.EVENT_TYPE_OUTPUT,
            EventType.ERROR: messages.TaskEvent.EVENT_TYPE_ERROR,
            EventType.COMPLETED: messages.TaskEvent.EVENT_TYPE_COMPLETED,
        }[event_type]
    )
