"""Typed asynchronous client for the micro-agent gRPC service."""

from collections.abc import AsyncIterator
from typing import cast

import grpc  # type: ignore[import-untyped]

from app.backend.core.config import settings
from src import agent_messaging_pb2 as messages
from src import agent_messaging_pb2_grpc as services


class AgentExecutionClient:
    """Manage a reusable gRPC channel and typed agent RPCs."""

    def __init__(self, target: str | None = None) -> None:
        options = [
            ("grpc.max_receive_message_length", settings.network_max_message_bytes),
            ("grpc.max_send_message_length", settings.network_max_message_bytes),
        ]
        resolved_target = target or settings.grpc_target
        if settings.grpc_certificate is None:
            self._channel = grpc.aio.insecure_channel(resolved_target, options=options)
        else:
            credentials = grpc.ssl_channel_credentials(settings.grpc_certificate.read_bytes())
            self._channel = grpc.aio.secure_channel(resolved_target, credentials, options=options)
        self._stub = services.AgentExecutionServiceStub(self._channel)  # type: ignore[no-untyped-call]

    async def execute(self, request: messages.AgentTaskRequest) -> messages.AgentTaskResponse:
        """Submit a task using the configured deadline."""
        timeout = request.timeout_seconds if request.timeout_seconds > 0 else 30
        response = await self._stub.ExecuteTask(request, timeout=timeout)
        return cast(messages.AgentTaskResponse, response)

    async def report_heartbeat(
        self, heartbeat: messages.AgentHeartbeat
    ) -> messages.HeartbeatAcknowledgement:
        """Report agent health to the orchestration service."""
        response = await self._stub.ReportHeartbeat(heartbeat, timeout=10)
        return cast(messages.HeartbeatAcknowledgement, response)

    async def stream_task_events(self, task_id: str) -> AsyncIterator[messages.TaskEvent]:
        """Yield server-streamed events for a task."""
        call = self._stub.StreamTaskEvents(messages.TaskEventRequest(task_id=task_id))
        async for event in call:
            yield event

    async def close(self) -> None:
        """Close the underlying HTTP/2 gRPC channel."""
        await self._channel.close()

    async def __aenter__(self) -> "AgentExecutionClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()
