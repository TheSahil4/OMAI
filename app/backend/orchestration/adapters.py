"""Framework-neutral extension point for future orchestration engines."""

from typing import Protocol

from app.backend.orchestration.contracts import OrchestrationRequest, OrchestrationResult


class OrchestrationFrameworkAdapter(Protocol):
    """Compatibility contract only; LangGraph is the sole Stage 10 implementation."""

    @property
    def framework_id(self) -> str: ...

    async def execute(self, request: OrchestrationRequest) -> OrchestrationResult: ...

    async def cancel(self, request_id: str) -> bool: ...

    async def shutdown(self) -> None: ...
