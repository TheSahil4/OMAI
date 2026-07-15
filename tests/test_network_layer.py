"""Stage 5 network contract and transport tests."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

from pydantic import SecretStr

from app.backend.api.websocket import _serve_connection
from app.backend.core.config import Settings
from app.backend.grpc.service import AgentExecutionService
from app.backend.network.events import EventType, TaskEvent
from app.backend.server import build_hypercorn_config
from src import agent_messaging_pb2 as messages


class FakeContext:
    async def abort(self, code: object, details: str) -> None:
        raise RuntimeError(f"{code}: {details}")


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent_text: list[str] = []
        self.sent_json: list[object] = []
        self.event_sent = asyncio.Event()

    async def receive_json(self) -> object:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def send_text(self, data: str) -> None:
        self.sent_text.append(data)
        self.event_sent.set()

    async def send_json(self, data: object) -> None:
        self.sent_json.append(data)


async def one_event() -> AsyncIterator[TaskEvent]:
    yield TaskEvent(task_id="task-1", event_type=EventType.TOKEN_USAGE, tokens_consumed=42)
    await asyncio.Event().wait()


def test_proto_exposes_all_network_methods() -> None:
    service = messages.DESCRIPTOR.services_by_name["AgentExecutionService"]
    assert [method.name for method in service.methods] == ["ExecuteTask", "ReportHeartbeat", "StreamTaskEvents"]
    assert service.methods_by_name["StreamTaskEvents"].server_streaming


def test_heartbeat_service_acknowledges_agent() -> None:
    service = AgentExecutionService()
    request = messages.AgentHeartbeat(agent_id="agent-1", timestamp=1)
    response = asyncio.run(service.ReportHeartbeat(request, cast(Any, FakeContext())))
    assert response.agent_id == "agent-1"
    assert response.accepted is True


def test_websocket_serializes_task_event() -> None:
    async def scenario() -> FakeWebSocket:
        websocket = FakeWebSocket()
        serving = asyncio.create_task(_serve_connection(cast(Any, websocket), one_event()))
        await asyncio.wait_for(websocket.event_sent.wait(), timeout=1)
        serving.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await serving
        return websocket

    websocket = asyncio.run(scenario())
    event = json.loads(websocket.sent_text[0])
    assert event["event_type"] == "token_usage"
    assert event["tokens_consumed"] == 42


def test_http_server_advertises_http2() -> None:
    config = build_hypercorn_config()
    assert config.alpn_protocols[0] == "h2"
    assert config.websocket_max_message_size > 0


def test_production_http_server_enforces_http2_only() -> None:
    config = build_hypercorn_config(
        Settings(
            environment="production",
            network_api_key=SecretStr("test-secret"),
            http2_certificate=Path("server.crt"),
            http2_private_key=Path("server.key"),
            grpc_certificate=Path("server.crt"),
            grpc_private_key=Path("server.key"),
        )
    )
    assert config.alpn_protocols == ["h2"]
    assert config.certfile == "server.crt"
