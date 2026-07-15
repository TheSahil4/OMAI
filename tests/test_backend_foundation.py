"""Foundation tests for API, configuration, tasks, and contracts."""

import asyncio
from typing import Any, cast

import pytest
from fastapi import HTTPException
from pydantic import JsonValue, ValidationError

from app.backend.main import liveness, readiness
from app.backend.worker.tasks import ping
from src.schemas.execution_schemas import AgentExecutionRequest, AgentRole, SecurityGuardrails


class FakeRedis:
    """Minimal async Redis substitute for readiness tests."""

    def __init__(self, *, available: bool) -> None:
        self.available = available
        self.closed = False

    async def ping(self) -> bool:
        if not self.available:
            raise ConnectionError("unavailable")
        return True

    async def aclose(self) -> None:
        self.closed = True


def test_liveness() -> None:
    assert asyncio.run(liveness()) == {"status": "ok"}


def test_readiness_closes_redis() -> None:
    redis = FakeRedis(available=True)
    result = asyncio.run(readiness(cast(Any, redis)))
    assert result == {"status": "ready"}
    assert redis.closed


def test_readiness_reports_unavailable_dependency() -> None:
    redis = FakeRedis(available=False)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(readiness(cast(Any, redis)))
    assert exc_info.value.status_code == 503
    assert redis.closed


def test_worker_ping_task() -> None:
    assert ping.run() == {"status": "ok"}


def test_execution_context_rejects_non_json_values() -> None:
    with pytest.raises(ValidationError):
        AgentExecutionRequest(
            role=AgentRole.CODER,
            instruction="Perform this validated coding operation.",
            context_variables={"invalid": cast(JsonValue, object())},
        )


def test_terminal_execution_defaults_to_denied() -> None:
    assert SecurityGuardrails().allowed_commands == ()
