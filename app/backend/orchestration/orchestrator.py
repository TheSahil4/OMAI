"""Bounded LangGraph orchestration over the shared Stage 9 RuntimeManager."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, cast

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.backend.core.system_log import SystemLog
from app.backend.memory.contracts import MemoryCreate, MemoryType
from app.backend.memory.service import MemoryService
from app.backend.orchestration.agents import (
    AgentExecutionError,
    CodingAgent,
    CoordinatorAgent,
    MemoryAgent,
    PlannerAgent,
    ResearchAgent,
    RuntimeBackedAgent,
    ToolExecutionAgent,
)
from app.backend.orchestration.contracts import (
    AgentGraphState,
    AgentRole,
    OrchestrationRequest,
    OrchestrationResult,
    OrchestrationStatus,
)
from app.backend.rag.service import RAGService
from app.backend.runtime.manager import RuntimeManager


class AgentOrchestrator:
    """Application-scoped coordinator; HybridRouter remains the route authority."""

    _COMPLEX_MARKERS = frozenset(
        {"architecture", "analyze", "build", "debug", "implement", "migrate", "plan", "refactor", "research"}
    )

    def __init__(
        self,
        runtime_manager: RuntimeManager,
        *,
        memory_service: MemoryService | None = None,
        rag_service: RAGService | None = None,
        system_log: SystemLog | None = None,
    ) -> None:
        self.runtime_manager = runtime_manager
        self.memory_service = memory_service
        self.system_log = system_log or SystemLog("omai.orchestration")
        self._tasks: dict[str, asyncio.Task[OrchestrationResult]] = {}
        self._checkpointer = InMemorySaver()
        self._agents: dict[AgentRole, RuntimeBackedAgent] = {
            AgentRole.COORDINATOR: CoordinatorAgent(runtime_manager, self.system_log),
            AgentRole.PLANNER: PlannerAgent(runtime_manager, self.system_log),
            AgentRole.RESEARCH: ResearchAgent(runtime_manager, self.system_log, rag_service),
            AgentRole.CODING: CodingAgent(runtime_manager, self.system_log),
            AgentRole.MEMORY: MemoryAgent(runtime_manager, self.system_log, memory_service),
            AgentRole.TOOL_EXECUTION: ToolExecutionAgent(runtime_manager, self.system_log),
        }
        self._graph = self._build_graph()
        self._bounded_live_graph = self._build_bounded_live_graph()

    async def execute(self, request: OrchestrationRequest) -> OrchestrationResult:
        if request.request_id in self._tasks:
            return await self._tasks[request.request_id]
        task = asyncio.create_task(self._execute_bounded(request), name=f"orchestration:{request.request_id}")
        self._tasks[request.request_id] = task
        try:
            return await task
        finally:
            self._tasks.pop(request.request_id, None)

    async def cancel(self, request_id: str) -> bool:
        task = self._tasks.get(request_id)
        if task is None or task.done():
            return False
        task.cancel()
        self.system_log.event("orchestration_cancelled", metadata={"request_id": request_id})
        return True

    async def health(self) -> dict[str, object]:
        try:
            resources = await self.runtime_manager.health()
            ready = any(resource.inference_ready for resource in resources.values())
        except Exception as exc:
            self.system_log.failure("orchestration_health_failed", exc)
            ready = False
        return {
            "status": "READY" if ready else "DEGRADED",
            "framework": "langgraph",
            "active_executions": len(self._tasks),
            "agents": tuple(role.value for role in self._agents),
        }

    async def shutdown(self) -> None:
        tasks = tuple(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _execute_bounded(self, request: OrchestrationRequest) -> OrchestrationResult:
        started = datetime.now(UTC)
        runtime_id = "ollama" if request.provider == "local" else "vllm"
        try:
            model_id = self._configured_model(runtime_id)
        except AgentExecutionError as exc:
            return OrchestrationResult(
                request_id=request.request_id,
                status=OrchestrationStatus.FAILED,
                error_code=exc.code,
                started_at=started,
            )
        is_complex = self._is_complex(request)
        required_steps = 3 if request.execution_profile == "bounded_live" else 7
        if is_complex and request.max_steps < required_steps:
            return OrchestrationResult(
                request_id=request.request_id,
                status=OrchestrationStatus.FAILED,
                error_code="STEP_LIMIT_TOO_LOW",
                started_at=started,
            )
        state: AgentGraphState = {
            "request": request,
            "runtime_id": runtime_id,
            "model_id": model_id,
            "is_complex": is_complex,
            "outputs": {},
            "path": [],
            "final_output": "",
            "failed": False,
            "error_code": "",
        }
        self.system_log.event(
            "orchestration_started",
            metadata={
                "request_id": request.request_id,
                "runtime_id": runtime_id,
                "complex": is_complex,
                "max_steps": request.max_steps,
            },
        )
        try:
            async with asyncio.timeout(request.timeout_ms / 1_000):
                if request.preferred_role is not None:
                    output = await self._agents[request.preferred_role].execute(
                        request,
                        runtime_id=runtime_id,
                        model_id=model_id,
                    )
                    result = {
                        **state,
                        "outputs": {request.preferred_role.value: output},
                        "path": [request.preferred_role.value],
                        "final_output": output.content,
                    }
                elif is_complex:
                    graph = self._bounded_live_graph if request.execution_profile == "bounded_live" else self._graph
                    result = await graph.ainvoke(
                        state,
                        config={
                            "configurable": {"thread_id": request.session_id, "checkpoint_ns": request.user_id},
                            "recursion_limit": request.max_steps + 4,
                        },
                    )
                else:
                    result = await self._execute_direct(state)
        except asyncio.CancelledError:
            return OrchestrationResult(
                request_id=request.request_id,
                status=OrchestrationStatus.CANCELLED,
                error_code="REQUEST_CANCELLED",
                started_at=started,
            )
        except TimeoutError:
            return OrchestrationResult(
                request_id=request.request_id,
                status=OrchestrationStatus.FAILED,
                error_code="REQUEST_TIMEOUT",
                started_at=started,
            )
        except Exception as exc:
            self.system_log.failure("orchestration_failed", exc, metadata={"request_id": request.request_id})
            code = exc.code if isinstance(exc, AgentExecutionError) else "ORCHESTRATION_FAILED"
            return OrchestrationResult(
                request_id=request.request_id,
                status=OrchestrationStatus.FAILED,
                error_code=code,
                started_at=started,
            )
        typed = cast(AgentGraphState, result)
        if request.execution_profile == "bounded_live" and self.memory_service is not None and typed["final_output"]:
            await self.memory_service.add_memory(
                MemoryCreate(
                    user_id=request.user_id,
                    session_id=request.session_id,
                    memory_type=MemoryType.TASK,
                    content=typed["final_output"],
                    metadata={"source": "bounded_live_orchestration", "request_id": request.request_id},
                )
            )
        outputs = tuple(typed["outputs"][name] for name in typed["path"] if name in typed["outputs"])
        return OrchestrationResult(
            request_id=request.request_id,
            status=OrchestrationStatus.COMPLETED,
            output=typed["final_output"],
            execution_path=tuple(AgentRole(name) for name in typed["path"]),
            agent_outputs=outputs,
            checkpoint_id=f"{request.user_id}:{request.session_id}:{request.request_id}",
            started_at=started,
        )

    async def _execute_direct(self, state: AgentGraphState) -> AgentGraphState:
        output = await self._agents[AgentRole.COORDINATOR].execute(
            state["request"],
            runtime_id=state["runtime_id"],
            model_id=state["model_id"],
        )
        return {
            **state,
            "outputs": {AgentRole.COORDINATOR.value: output},
            "path": [AgentRole.COORDINATOR.value],
            "final_output": output.content,
        }

    def _build_graph(self) -> Any:
        graph = StateGraph(AgentGraphState)
        graph_api = cast(Any, graph)
        graph_api.add_node("coordinator", self._node(AgentRole.COORDINATOR))
        graph_api.add_node("planner", self._node(AgentRole.PLANNER))
        graph_api.add_node("research", self._node(AgentRole.RESEARCH))
        graph_api.add_node("coding", self._node(AgentRole.CODING))
        graph_api.add_node("memory", self._node(AgentRole.MEMORY))
        graph_api.add_node("tool_execution", self._node(AgentRole.TOOL_EXECUTION))
        graph_api.add_node("finalize", self._finalize)
        graph_api.add_edge(START, "coordinator")
        graph_api.add_conditional_edges(
            "coordinator", self._route_after_coordinator, {"direct": END, "complex": "planner"}
        )
        graph_api.add_edge("planner", "research")
        graph_api.add_edge("research", "coding")
        graph_api.add_edge("coding", "memory")
        graph_api.add_edge("memory", "tool_execution")
        graph_api.add_edge("tool_execution", "finalize")
        graph_api.add_edge("finalize", END)
        return graph_api.compile(checkpointer=self._checkpointer)

    def _build_bounded_live_graph(self) -> Any:
        """Build the three-call LangGraph path used by controlled live checks."""
        graph = StateGraph(AgentGraphState)
        graph_api = cast(Any, graph)
        graph_api.add_node("planner", self._node(AgentRole.PLANNER))
        graph_api.add_node("coding", self._node(AgentRole.CODING))
        graph_api.add_node("finalize", self._finalize)
        graph_api.add_edge(START, "planner")
        graph_api.add_edge("planner", "coding")
        graph_api.add_edge("coding", "finalize")
        graph_api.add_edge("finalize", END)
        return graph_api.compile(checkpointer=self._checkpointer)

    def _node(self, role: AgentRole) -> Callable[[AgentGraphState], Awaitable[AgentGraphState]]:
        async def run(state: AgentGraphState) -> AgentGraphState:
            context = "\n\n".join(output.content for output in state["outputs"].values())
            if (
                role is AgentRole.PLANNER
                and not state["path"]
                and self.memory_service is not None
                and state["request"].execution_profile == "bounded_live"
            ):
                records = await self.memory_service.get_session_memory(
                    state["request"].user_id, state["request"].session_id, limit=5
                )
                memory_context = "\n".join(record.content for record in records)
                if memory_context:
                    context = f"Relevant session memory:\n{memory_context}"
            output = await self._agents[role].execute(
                state["request"], runtime_id=state["runtime_id"], model_id=state["model_id"], context=context
            )
            outputs = dict(state["outputs"])
            outputs[role.value] = output
            path = [*state["path"], role.value]
            final = (
                output.content if role is AgentRole.COORDINATOR and not state["is_complex"] else state["final_output"]
            )
            return {**state, "outputs": outputs, "path": path, "final_output": final}

        return run

    async def _finalize(self, state: AgentGraphState) -> AgentGraphState:
        context = "\n\n".join(f"{name}: {output.content}" for name, output in state["outputs"].items())
        output = await self._agents[AgentRole.COORDINATOR].execute(
            state["request"], runtime_id=state["runtime_id"], model_id=state["model_id"], context=context
        )
        outputs = dict(state["outputs"])
        outputs["coordinator"] = output
        return {
            **state,
            "outputs": outputs,
            "path": [*state["path"], "coordinator"],
            "final_output": output.content,
        }

    @staticmethod
    def _route_after_coordinator(state: AgentGraphState) -> str:
        return "complex" if state["is_complex"] else "direct"

    def _configured_model(self, runtime_id: str) -> str:
        provider = self.runtime_manager.registry.get(runtime_id)
        configuration = getattr(provider, "configuration", None)
        model = getattr(configuration, "model", None)
        if not isinstance(model, str) or not model:
            raise AgentExecutionError("MODEL_NOT_CONFIGURED", f"No model configured for {runtime_id}")
        return model

    def _is_complex(self, request: OrchestrationRequest) -> bool:
        if request.complexity != "auto":
            return request.complexity == "complex"
        words = request.prompt.lower().split()
        return len(words) > 40 or any(marker in request.prompt.lower() for marker in self._COMPLEX_MARKERS)
