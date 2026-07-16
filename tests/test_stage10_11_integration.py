"""Cross-stage integration tests for optional-service isolation."""

import asyncio
from typing import Any, cast

import httpx

from app.backend import main
from app.backend.orchestration.bootstrap import get_agent_orchestrator
from app.backend.runtime.bootstrap import get_runtime_manager


def test_orchestrator_reuses_application_runtime_manager() -> None:
    assert get_agent_orchestrator().runtime_manager is get_runtime_manager()


def test_core_startup_survives_memory_provider_failure() -> None:
    class Runtime:
        async def initialize(self) -> None:
            return None

        async def shutdown(self) -> None:
            return None

    class Memory:
        async def start_background(self) -> None:
            return None

        async def shutdown(self) -> None:
            return None

    class Orchestrator:
        async def shutdown(self) -> None:
            return None

    original_runtime = main.get_runtime_manager
    original_memory = main.get_memory_service
    original_orchestrator = main.get_agent_orchestrator
    main.get_runtime_manager = cast(Any, lambda: Runtime())
    main.get_memory_service = cast(Any, lambda: Memory())
    main.get_agent_orchestrator = cast(Any, lambda: Orchestrator())

    async def scenario() -> None:
        try:
            async with main.lifespan(main.app):
                transport = httpx.ASGITransport(app=main.app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    response = await client.get("/health/live")
                    assert response.status_code == 200
                    assert response.json() == {"status": "ok"}
        finally:
            main.get_runtime_manager = original_runtime
            main.get_memory_service = original_memory
            main.get_agent_orchestrator = original_orchestrator

    asyncio.run(scenario())
