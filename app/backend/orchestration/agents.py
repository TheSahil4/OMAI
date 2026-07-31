"""Specialized agents that execute exclusively through RuntimeManager."""

import asyncio
from time import monotonic

from app.backend.core.system_log import SystemLog
from app.backend.memory.service import MemoryService
from app.backend.orchestration.contracts import AgentOutput, AgentRole, OrchestrationRequest
from app.backend.prompting.bootstrap import get_prompt_service
from app.backend.prompting.contracts import PromptTrace
from app.backend.rag.contracts import RAGSearchRequest
from app.backend.rag.service import RAGService
from app.backend.runtime.contracts import PrivacyClassification, RuntimeGenerationRequest, RuntimeMessage
from app.backend.runtime.manager import RuntimeManager


class AgentExecutionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class RuntimeBackedAgent:
    def __init__(self, role: AgentRole, manager: RuntimeManager, system_log: SystemLog) -> None:
        self.role = role
        self.manager = manager
        self.system_log = system_log

    async def execute(
        self,
        request: OrchestrationRequest,
        *,
        runtime_id: str,
        model_id: str,
        context: str = "",
    ) -> AgentOutput:
        last_error: AgentExecutionError | None = None
        for attempt in range(1, request.max_retries + 2):
            started = monotonic()
            runtime_request = RuntimeGenerationRequest(
                request_id=f"{request.request_id}:{self.role.value}:{attempt}",
                model_id=model_id,
                messages=(RuntimeMessage(role="user", content=request.prompt),),
                system_prompt=get_prompt_service().registry.render_prompt(
                    f"agent.{self.role.value}", {"context": context[-20_000:]}, agent=self.role.value
                ),
                max_tokens=request.max_tokens_per_call,
                timeout_ms=min(request.timeout_ms, 120_000),
                metadata={"orchestration_role": self.role.value, "parent_request_id": request.request_id},
                privacy_classification=PrivacyClassification(request.privacy_classification),
                idempotent=True,
            )
            result = await self.manager.dispatch(runtime_id, runtime_request)
            if result.status == "COMPLETED" and result.generated_text:
                duration = (monotonic() - started) * 1_000
                self.system_log.event(
                    "agent_execution_completed",
                    metadata={
                        "request_id": request.request_id,
                        "agent_role": self.role.value,
                        "runtime_id": runtime_id,
                        "attempt": attempt,
                        "duration_ms": round(duration),
                    },
                )
                get_prompt_service().record(
                    PromptTrace(
                        request_id=request.request_id,
                        prompt_id=f"agent.{self.role.value}",
                        prompt_version=1,
                        agent=self.role.value,
                        runtime=runtime_id,
                        model=model_id,
                        success=True,
                        latency_ms=duration,
                        retries=attempt - 1,
                        estimated_tokens=(len(request.prompt) + len(context)) // 4,
                    )
                )
                return AgentOutput(
                    role=self.role,
                    content=result.generated_text,
                    runtime_id=runtime_id,
                    model_id=model_id,
                    attempt=attempt,
                    duration_ms=duration,
                )
            code = result.error.code.value if result.error else "AGENT_EXECUTION_FAILED"
            last_error = AgentExecutionError(code, result.error.user_message if result.error else "Agent failed")
            if attempt <= request.max_retries and (result.error is None or result.error.retryable):
                await asyncio.sleep(min(0.25 * 2 ** (attempt - 1), 2.0))
                continue
            break
        assert last_error is not None
        raise last_error


class CoordinatorAgent(RuntimeBackedAgent):
    def __init__(self, manager: RuntimeManager, system_log: SystemLog) -> None:
        super().__init__(AgentRole.COORDINATOR, manager, system_log)


class PlannerAgent(RuntimeBackedAgent):
    def __init__(self, manager: RuntimeManager, system_log: SystemLog) -> None:
        super().__init__(AgentRole.PLANNER, manager, system_log)


class ResearchAgent(RuntimeBackedAgent):
    def __init__(self, manager: RuntimeManager, system_log: SystemLog, rag_service: RAGService | None = None) -> None:
        super().__init__(AgentRole.RESEARCH, manager, system_log)
        self.rag_service = rag_service

    async def execute(
        self,
        request: OrchestrationRequest,
        *,
        runtime_id: str,
        model_id: str,
        context: str = "",
    ) -> AgentOutput:
        if self.rag_service is not None:
            results = await self.rag_service.retrieve(
                RAGSearchRequest(
                    query=request.prompt,
                    user_id=request.user_id,
                    session_id=request.session_id,
                    limit=6,
                )
            )
            rag_context = self.rag_service.build_context(results)
            if rag_context:
                context = f"{context}\nIndexed document context:\n{rag_context}"
        return await super().execute(request, runtime_id=runtime_id, model_id=model_id, context=context)


class CodingAgent(RuntimeBackedAgent):
    def __init__(self, manager: RuntimeManager, system_log: SystemLog) -> None:
        super().__init__(AgentRole.CODING, manager, system_log)


class MemoryAgent(RuntimeBackedAgent):
    def __init__(
        self, manager: RuntimeManager, system_log: SystemLog, memory_service: MemoryService | None = None
    ) -> None:
        super().__init__(AgentRole.MEMORY, manager, system_log)
        self.memory_service = memory_service

    async def execute(
        self,
        request: OrchestrationRequest,
        *,
        runtime_id: str,
        model_id: str,
        context: str = "",
    ) -> AgentOutput:
        if self.memory_service is not None:
            records = await self.memory_service.get_session_memory(request.user_id, request.session_id, limit=20)
            memory_context = "\n".join(record.content for record in records)
            context = f"{context}\nRelevant session memory:\n{memory_context}" if memory_context else context
        return await super().execute(
            request,
            runtime_id=runtime_id,
            model_id=model_id,
            context=context,
        )


class ToolExecutionAgent(RuntimeBackedAgent):
    def __init__(self, manager: RuntimeManager, system_log: SystemLog) -> None:
        super().__init__(AgentRole.TOOL_EXECUTION, manager, system_log)
