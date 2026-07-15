"""Configuration-isolated provider used when one optional runtime is invalid."""

from collections.abc import AsyncIterator, Mapping

from app.backend.runtime.contracts import (
    RuntimeCapability,
    RuntimeConfiguration,
    RuntimeErrorCode,
    RuntimeGenerationRequest,
    RuntimeGenerationResult,
    RuntimeModelInfo,
    RuntimeModelStatus,
    RuntimeProvider,
    RuntimeResourceStatus,
    RuntimeStatus,
    RuntimeStreamChunk,
    TokenCount,
)
from app.backend.runtime.errors import RuntimeErrorMapper


class UnavailableRuntimeProvider(RuntimeProvider):
    def __init__(self, runtime_id: str, diagnostic: str) -> None:
        self.runtime_id = runtime_id
        self.diagnostic = diagnostic
        self.configuration = RuntimeConfiguration(runtime_id=runtime_id, enabled=False)

    async def initialize(self) -> RuntimeStatus:
        return RuntimeStatus.ERROR

    async def health_check(self) -> RuntimeResourceStatus:
        return await self.get_resource_status()

    async def list_models(self) -> tuple[RuntimeModelInfo, ...]:
        return ()

    async def get_model_info(self, model_id: str) -> RuntimeModelInfo:
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.UNKNOWN)

    async def load_model(self, model_id: str, options: Mapping[str, object] | None = None) -> RuntimeModelInfo:
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.ERROR)

    async def unload_model(self, model_id: str) -> RuntimeModelInfo:
        return RuntimeModelInfo(model_id=model_id, status=RuntimeModelStatus.ERROR)

    async def generate(self, request: RuntimeGenerationRequest) -> RuntimeGenerationResult:
        error = RuntimeErrorMapper.map(
            ValueError(self.diagnostic),
            runtime_id=self.runtime_id,
            model_id=request.model_id,
            request_id=request.request_id,
            default_code=RuntimeErrorCode.CONFIGURATION_INVALID,
        ).model_copy(update={"code": RuntimeErrorCode.CONFIGURATION_INVALID, "fallback_allowed": True})
        return RuntimeGenerationResult(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            status="FAILED",
            fallback_requested=True,
            fallback_reason=error.code,
            error=error,
        )

    async def generate_stream(self, request: RuntimeGenerationRequest) -> AsyncIterator[RuntimeStreamChunk]:
        result = await self.generate(request)
        yield RuntimeStreamChunk(
            request_id=request.request_id,
            runtime=self.runtime_id,
            model_id=request.model_id,
            sequence=0,
            done=True,
            error=result.error,
        )

    async def tokenize(self, text: str, model_id: str) -> TokenCount:
        return TokenCount(count=max(1, len(text.encode()) // 4), exact=False, source="byte_estimate")

    async def cancel(self, request_id: str) -> bool:
        return False

    def get_capabilities(self, model_id: str | None = None) -> tuple[RuntimeCapability, ...]:
        return ()

    async def get_resource_status(self) -> RuntimeResourceStatus:
        return RuntimeResourceStatus(runtime_id=self.runtime_id, status=RuntimeStatus.ERROR, can_accept=False)

    async def shutdown(self) -> None:
        return
