"""Stage 10 LangGraph orchestration tests without real model inference."""

import asyncio
from types import SimpleNamespace
from typing import cast

from app.backend.orchestration.contracts import AgentRole, OrchestrationRequest, OrchestrationStatus
from app.backend.orchestration.orchestrator import AgentOrchestrator
from app.backend.runtime.contracts import RuntimeGenerationRequest, RuntimeGenerationResult
from app.backend.runtime.manager import RuntimeManager


class FakeRegistry:
    def get(self, runtime_id: str) -> object:
        model = "qwen-test" if runtime_id == "ollama" else "cloud-test"
        return SimpleNamespace(configuration=SimpleNamespace(model=model))


class FakeRuntimeManager:
    def __init__(self, *, failures: int = 0, delay: float = 0) -> None:
        self.registry = FakeRegistry()
        self.failures = failures
        self.delay = delay
        self.requests: list[RuntimeGenerationRequest] = []

    async def dispatch(self, runtime_id: str, request: RuntimeGenerationRequest) -> RuntimeGenerationResult:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.failures:
            self.failures -= 1
            return RuntimeGenerationResult(
                request_id=request.request_id,
                runtime=runtime_id,
                model_id=request.model_id,
                status="FAILED",
            )
        role = request.metadata.get("orchestration_role", "unknown")
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=runtime_id,
            model_id=request.model_id,
            status="COMPLETED",
            generated_text=f"{role}-output",
        )


def request(**updates: object) -> OrchestrationRequest:
    values: dict[str, object] = {
        "request_id": "request-1",
        "user_id": "user-1",
        "session_id": "session-1",
        "prompt": "Answer hello",
        "complexity": "simple",
    }
    values.update(updates)
    return OrchestrationRequest.model_validate(values)


def test_simple_request_executes_directly_through_runtime_manager() -> None:
    async def scenario() -> None:
        fake = FakeRuntimeManager()
        orchestrator = AgentOrchestrator(cast(RuntimeManager, fake))
        result = await orchestrator.execute(request())
        assert result.status is OrchestrationStatus.COMPLETED
        assert result.execution_path == (AgentRole.COORDINATOR,)
        assert result.output == "coordinator-output"
        assert len(fake.requests) == 1
        assert fake.requests[0].metadata["orchestration_role"] == "coordinator"

    asyncio.run(scenario())


def test_preferred_voice_role_executes_the_selected_existing_agent() -> None:
    async def scenario() -> None:
        fake = FakeRuntimeManager()
        orchestrator = AgentOrchestrator(cast(RuntimeManager, fake))
        result = await orchestrator.execute(request(preferred_role=AgentRole.CODING))
        assert result.status is OrchestrationStatus.COMPLETED
        assert result.execution_path == (AgentRole.CODING,)
        assert result.output == "coding-output"
        assert fake.requests[0].metadata["orchestration_role"] == "coding"

    asyncio.run(scenario())


def test_complex_request_runs_every_agent_in_langgraph() -> None:
    async def scenario() -> None:
        fake = FakeRuntimeManager()
        orchestrator = AgentOrchestrator(cast(RuntimeManager, fake))
        result = await orchestrator.execute(request(complexity="complex"))
        assert result.status is OrchestrationStatus.COMPLETED
        assert result.execution_path == (
            AgentRole.COORDINATOR,
            AgentRole.PLANNER,
            AgentRole.RESEARCH,
            AgentRole.CODING,
            AgentRole.MEMORY,
            AgentRole.TOOL_EXECUTION,
            AgentRole.COORDINATOR,
        )
        assert result.checkpoint_id == "user-1:session-1:request-1"
        assert len(fake.requests) == 7

    asyncio.run(scenario())


def test_agent_retry_is_bounded() -> None:
    async def scenario() -> None:
        fake = FakeRuntimeManager(failures=1)
        orchestrator = AgentOrchestrator(cast(RuntimeManager, fake))
        result = await orchestrator.execute(request(max_retries=1))
        assert result.status is OrchestrationStatus.COMPLETED
        assert len(fake.requests) == 2

    asyncio.run(scenario())


def test_cancellation_stops_active_graph() -> None:
    async def scenario() -> None:
        fake = FakeRuntimeManager(delay=1)
        orchestrator = AgentOrchestrator(cast(RuntimeManager, fake))
        execution = asyncio.create_task(orchestrator.execute(request()))
        await asyncio.sleep(0.01)
        assert await orchestrator.cancel("request-1") is True
        result = await execution
        assert result.status is OrchestrationStatus.CANCELLED

    asyncio.run(scenario())


def test_complex_request_respects_step_limit() -> None:
    async def scenario() -> None:
        orchestrator = AgentOrchestrator(cast(RuntimeManager, FakeRuntimeManager()))
        result = await orchestrator.execute(request(complexity="complex", max_steps=3))
        assert result.status is OrchestrationStatus.FAILED
        assert result.error_code == "STEP_LIMIT_TOO_LOW"

    asyncio.run(scenario())


def test_bounded_live_profile_uses_three_langgraph_model_calls() -> None:
    async def scenario() -> None:
        fake = FakeRuntimeManager()
        orchestrator = AgentOrchestrator(cast(RuntimeManager, fake))
        result = await orchestrator.execute(
            request(complexity="complex", execution_profile="bounded_live", max_steps=3)
        )
        assert result.status is OrchestrationStatus.COMPLETED
        assert result.execution_path == (AgentRole.PLANNER, AgentRole.CODING, AgentRole.COORDINATOR)
        assert len(fake.requests) == 3

    asyncio.run(scenario())
