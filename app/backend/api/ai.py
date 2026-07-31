"""Validated Stage 8 gateway to optional local and cloud AI runtimes."""

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from time import monotonic
from typing import Any, cast

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse

from app.backend.ai.adapters import AdapterUnavailableError, HttpInferenceAdapter, InferenceAdapter
from app.backend.ai.schemas import (
    AudioRequest,
    BatchEmbeddingRequest,
    InferenceRequest,
    ModelStatus,
    RerankRequest,
    ResourceStatus,
    RuntimeLoadRequest,
    TextRequest,
)
from app.backend.core.config import settings
from app.backend.core.system_log import SystemLog
from app.backend.orchestration.bootstrap import get_agent_orchestrator
from app.backend.orchestration.contracts import AgentRole, OrchestrationRequest, OrchestrationStatus
from app.backend.prompting.bootstrap import get_prompt_service
from app.backend.rag.contracts import RAGSearchRequest
from app.backend.runtime.bootstrap import get_runtime_manager
from app.backend.runtime.contracts import (
    PrivacyClassification,
    RuntimeGenerationRequest,
    RuntimeMessage,
    RuntimeStreamChunk,
    RuntimeStatus,
)
from app.backend.runtime.manager import RuntimeReadinessError
from app.backend.voice.conversation import ConversationMetric, ExecutionRoute
from app.backend.voice.conversation_bootstrap import get_conversation_manager


def _voice_orchestration_role(route: ExecutionRoute) -> AgentRole | None:
    return {
        ExecutionRoute.CODING: AgentRole.CODING,
        ExecutionRoute.RESEARCH: AgentRole.RESEARCH,
        ExecutionRoute.ORCHESTRATION: AgentRole.COORDINATOR,
        ExecutionRoute.TOOL: AgentRole.TOOL_EXECUTION,
        ExecutionRoute.MEMORY: AgentRole.MEMORY,
    }.get(route)

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])
system_log = SystemLog(__name__)


def _adapter(url: str | None, *, health: bool = False, token: str | None = None) -> HttpInferenceAdapter:
    timeout = settings.ai_health_timeout_seconds if health else settings.ai_request_timeout_seconds
    return HttpInferenceAdapter(url, timeout=timeout, bearer_token=token)


def get_adapters(*, health: bool = False) -> dict[str, InferenceAdapter]:
    """Create stateless adapters; model runtimes remain independently deployable."""
    cloud_token = settings.ai_cloud_gateway_token.get_secret_value() if settings.ai_cloud_gateway_token else None
    return {
        "cloud": _adapter(settings.ai_cloud_gateway_url, health=health, token=cloud_token),
        "stt": _adapter(settings.ai_stt_service_url, health=health),
        "tts": _adapter(settings.ai_tts_service_url, health=health),
        "embedding": _adapter(settings.ai_embedding_service_url, health=health),
        "reranker": _adapter(settings.ai_reranker_service_url, health=health),
    }


def _normalized_resource(payload: Mapping[str, Any]) -> ResourceStatus:
    pressure = payload.get("estimated_vram_pressure")
    latency = payload.get("recent_latency_ms")
    return ResourceStatus(
        service_status=ModelStatus(str(payload.get("service_status", "DEGRADED")).upper()),
        loaded_model=payload.get("loaded_model") if isinstance(payload.get("loaded_model"), str) else None,
        queue_depth=max(0, int(payload.get("queue_depth", 0))),
        estimated_vram_pressure=float(pressure) if isinstance(pressure, int | float) else None,
        recent_latency_ms=float(latency) if isinstance(latency, int | float) else None,
        can_accept=payload.get("can_accept") is True,
        capabilities=tuple(item for item in payload.get("capabilities", []) if isinstance(item, str)),
    )


@router.get("/health/{service}", response_model=ResourceStatus)
async def ai_health(service: str) -> ResourceStatus:
    if service == "local":
        manager = get_runtime_manager()
        resource = await manager.resource_status("ollama")
        status_mapping = {
            RuntimeStatus.READY: ModelStatus.READY,
            RuntimeStatus.BUSY: ModelStatus.BUSY,
            RuntimeStatus.DEGRADED: ModelStatus.DEGRADED,
            RuntimeStatus.ERROR: ModelStatus.ERROR,
        }
        capabilities = []
        values = {capability.value for capability in resource.capabilities}
        if "TEXT_GENERATION" in values:
            capabilities.append("inference")
        if "CODE_GENERATION" in values:
            capabilities.append("coding")
        return ResourceStatus(
            service_status=status_mapping.get(resource.status, ModelStatus.UNAVAILABLE),
            loaded_model=resource.active_model,
            queue_depth=resource.queue_depth,
            estimated_vram_pressure=resource.estimated_vram_pressure,
            recent_latency_ms=resource.recent_latency_ms,
            can_accept=resource.can_accept,
            service_ready=resource.service_ready,
            model_ready=resource.model_ready,
            inference_ready=resource.inference_ready,
            provider_status=(resource.provider_status or resource.status).value,
            model_status=resource.model_status.value,
            capabilities=tuple(capabilities),
        )
    adapters = get_adapters(health=True)
    adapter = adapters.get(service)
    if adapter is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown AI service")
    try:
        return _normalized_resource(await adapter.health())
    except Exception as exc:
        system_log.failure("ai_health_failed", exc, metadata={"service": service})
        return ResourceStatus(service_status=ModelStatus.UNAVAILABLE, can_accept=False)


async def _invoke(service: str, path: str, payload: Mapping[str, object]) -> Mapping[str, Any]:
    adapter = get_adapters()[service]
    try:
        return await adapter.invoke(path, payload)
    except AdapterUnavailableError as exc:
        system_log.failure("ai_request_failed", exc, metadata={"service": service})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{service} service unavailable",
        ) from exc


@router.post("/voice/transcribe")
async def transcribe(request: AudioRequest) -> Mapping[str, Any]:
    payload = request.model_dump()
    payload["model"] = request.model or settings.ai_stt_model
    return await _invoke("stt", "/v1/transcribe", payload)


@router.post("/voice/synthesize")
async def synthesize(request: TextRequest) -> Mapping[str, Any]:
    payload = request.model_dump()
    payload["provider"] = settings.ai_tts_provider
    return await _invoke("tts", "/v1/synthesize", payload)


@router.post("/embeddings")
async def embeddings(request: BatchEmbeddingRequest) -> Mapping[str, Any]:
    payload = request.model_dump()
    payload["model"] = request.model or settings.ai_embedding_model
    return await _invoke("embedding", "/v1/embeddings", payload)


@router.post("/runtime/{runtime_id}/ensure-ready")
async def ensure_runtime_ready(runtime_id: str, request: RuntimeLoadRequest) -> Mapping[str, Any]:
    manager = get_runtime_manager()
    try:
        binding = await manager.ensure_model_ready(runtime_id, request.model_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown runtime") from exc
    except RuntimeReadinessError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": exc.code.value, "message": str(exc), "runtime_id": runtime_id},
        ) from exc
    return binding.model_dump(mode="json")


@router.post("/inference/{provider}")
async def inference(provider: str, request: InferenceRequest) -> Mapping[str, Any]:
    if provider not in {"local", "cloud"}:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown inference provider")
    if provider == "local":
        manager = get_runtime_manager()
        runtime_request = RuntimeGenerationRequest(
            request_id=request.request_id,
            model_id=request.model or settings.ai_local_model,
            prompt=request.prompt,
            messages=tuple(RuntimeMessage(role=message.role, content=message.content) for message in request.messages),
            system_prompt=request.system_prompt,
            temperature=request.temperature,
            top_p=request.top_p,
            max_tokens=request.max_tokens,
            stop_sequences=request.stop_sequences,
            tools=request.tools,
            response_format=request.response_format,
            stream=False,
            timeout_ms=request.timeout_ms or settings.runtime_ollama_request_timeout_ms,
            metadata=request.metadata,
            privacy_classification=PrivacyClassification(request.privacy_classification),
            idempotent=request.idempotent,
            fallback_depth=request.fallback_depth,
            attempted_runtimes=request.attempted_runtimes,
        )
        result = await manager.dispatch("ollama", runtime_request)
        response = result.model_dump(mode="json")
        response["output"] = result.generated_text
        response["provider"] = "local"
        return response
    payload = request.model_dump()
    payload["model"] = request.model or settings.ai_cloud_model
    return await _invoke(provider, "/v1/inference", payload)


@router.post("/inference/local/stream")
async def local_inference_stream(request: InferenceRequest) -> StreamingResponse:
    voice_request = request.metadata.get("source") in {"voice-chat", "voice-daemon"}
    conversation = get_conversation_manager()
    plan = None
    query = request.messages[-1].content if request.messages else request.prompt or ""
    runtime_messages = tuple(RuntimeMessage(role=message.role, content=message.content) for message in request.messages)
    system_prompt = get_prompt_service().registry.render_prompt(
        "chat.default", {"context": request.system_prompt or ""}, agent="chat"
    )
    if voice_request:
        session_id = str(request.metadata.get("session_id", "voice-default"))
        cleaned_query, plan = conversation.prepare(session_id, query)
        query = cleaned_query
        compressed = list(conversation.window.compress(request.messages))
        if compressed and compressed[-1]["role"] == "user":
            compressed[-1]["content"] = cleaned_query
        runtime_messages = tuple(
            RuntimeMessage(role=cast(Any, item["role"]), content=item["content"]) for item in compressed
        )
        system_prompt = (
            f"{system_prompt}\n{conversation.response_modes.instruction(plan)}\n"
            "This is a voice conversation. Put the direct answer first. Do not read code, JSON, logs, "
            "stack traces, URLs, or markdown aloud; summarize them and leave exact content on screen."
        )
    if request.metadata.get("rag_mode") is True or (
        voice_request and plan is not None and plan.route is ExecutionRoute.RAG
    ):
        from app.backend.rag.bootstrap import get_rag_service

        rag = get_rag_service()
        user_id = str(request.metadata.get("user_id", "control-plane-user"))
        session_id = str(request.metadata.get("session_id", "control-plane"))
        results = await rag.retrieve(
            RAGSearchRequest(query=query.removeprefix("@docs").strip(), user_id=user_id, session_id=session_id, limit=6)
        )
        context = rag.build_context(results)
        citations = rag.cite_sources(results)
        if context:
            safe_context = get_prompt_service().registry.sanitize_untrusted(
                f"Indexed documents:\n{context}\nSource metadata: {json.dumps(citations)}"
            )
            system_prompt = f"{system_prompt}\nAnswer using relevant indexed facts and cite filenames.\n{safe_context}"
    selected_model = request.model or settings.ai_local_model
    if voice_request and plan is not None and plan.route is ExecutionRoute.FAST_VOICE:
        selected_model = settings.voice_fast_model
    runtime_metadata = dict(request.metadata)
    if plan is not None:
        runtime_metadata.update(
            {
                "voice_intent": plan.intent,
                "voice_route": plan.route,
                "voice_language": plan.language,
                "voice_detail_level": plan.detail_level,
                "voice_speaking_speed": plan.speaking_speed,
            }
        )
    runtime_request = RuntimeGenerationRequest(
        request_id=request.request_id,
        model_id=selected_model,
        prompt=request.prompt,
        messages=runtime_messages,
        system_prompt=system_prompt,
        temperature=request.temperature,
        top_p=request.top_p,
        max_tokens=plan.token_budget if plan is not None else request.max_tokens,
        stop_sequences=request.stop_sequences,
        response_format=request.response_format,
        stream=True,
        timeout_ms=request.timeout_ms or settings.runtime_ollama_request_timeout_ms,
        metadata=runtime_metadata,
        privacy_classification=PrivacyClassification(request.privacy_classification),
        idempotent=request.idempotent,
    )
    automation_requested = bool(voice_request and plan is not None and plan.route is ExecutionRoute.TOOL)
    preferred_role = _voice_orchestration_role(plan.route) if plan is not None and not automation_requested else None
    orchestration_request = (
        OrchestrationRequest(
            request_id=request.request_id,
            user_id=str(request.metadata.get("user_id", "local-voice-daemon")),
            session_id=str(request.metadata.get("session_id", "voice-default")),
            prompt=query,
            provider="local",
            complexity="complex" if plan is not None and plan.multipart else "simple",
            execution_profile="bounded_live",
            timeout_ms=request.timeout_ms or settings.runtime_ollama_request_timeout_ms,
            max_steps=3,
            max_tokens_per_call=max(32, min(2_048, plan.token_budget if plan is not None else 1_024)),
            privacy_classification=request.privacy_classification,
            preferred_role=preferred_role,
        )
        if voice_request and preferred_role is not None
        else None
    )

    async def events() -> AsyncIterator[bytes]:
        started = monotonic()
        first_token_ms: float | None = None
        output_characters = 0
        interrupted = False
        try:
            if automation_requested:
                from app.backend.automation.bootstrap import get_automation_service

                session_id = str(request.metadata.get("session_id", "voice-default"))
                automation_output = await get_automation_service().handle_voice(session_id, query)
                first_token_ms = (monotonic() - started) * 1_000
                output_characters = len(automation_output)
                yield (
                    RuntimeStreamChunk(
                        request_id=request.request_id,
                        runtime="automation",
                        model_id="deterministic-policy",
                        sequence=0,
                        text=automation_output,
                    ).model_dump_json()
                    + "\n"
                ).encode()
                yield (
                    RuntimeStreamChunk(
                        request_id=request.request_id,
                        runtime="automation",
                        model_id="deterministic-policy",
                        sequence=1,
                        done=True,
                        finish_reason="stop",
                    ).model_dump_json()
                    + "\n"
                ).encode()
            elif orchestration_request is not None:
                result = await get_agent_orchestrator().execute(orchestration_request)
                if result.status is not OrchestrationStatus.COMPLETED or not result.output:
                    raise RuntimeError(result.error_code or "voice orchestration failed")
                first_token_ms = (monotonic() - started) * 1_000
                output_characters = len(result.output)
                chunk = RuntimeStreamChunk(
                    request_id=request.request_id,
                    runtime="orchestration",
                    model_id=selected_model,
                    sequence=0,
                    text=result.output,
                )
                yield (chunk.model_dump_json() + "\n").encode()
                yield (
                    RuntimeStreamChunk(
                        request_id=request.request_id,
                        runtime="orchestration",
                        model_id=selected_model,
                        sequence=1,
                        done=True,
                        finish_reason="stop",
                    ).model_dump_json()
                    + "\n"
                ).encode()
            else:
                async for chunk in get_runtime_manager().generate_stream("ollama", runtime_request):
                    if chunk.text and first_token_ms is None:
                        first_token_ms = (monotonic() - started) * 1_000
                    output_characters += len(chunk.text)
                    yield (json.dumps(chunk.model_dump(mode="json")) + "\n").encode()
        except asyncio.CancelledError:
            interrupted = True
            if automation_requested:
                from app.backend.automation.bootstrap import get_automation_service

                await get_automation_service().executor.cancel()
            elif orchestration_request is not None:
                await get_agent_orchestrator().cancel(orchestration_request.request_id)
            raise
        finally:
            if voice_request and plan is not None:
                conversation.analytics.record(
                    ConversationMetric(
                        session_id=str(request.metadata.get("session_id", "voice-default")),
                        intent=plan.intent,
                        latency_ms=(monotonic() - started) * 1_000,
                        first_token_ms=first_token_ms,
                        output_characters=output_characters,
                        follow_up=plan.follow_up,
                        interrupted=interrupted,
                    )
                )

    return StreamingResponse(events(), media_type="application/x-ndjson")


@router.get("/runtimes")
async def runtime_statuses() -> Mapping[str, Any]:
    resources = await get_runtime_manager().health()
    return {runtime_id: resource.model_dump(mode="json") for runtime_id, resource in resources.items()}


@router.post("/rerank")
async def rerank(request: RerankRequest) -> Mapping[str, Any]:
    payload = request.model_dump()
    payload["model"] = request.model or settings.ai_reranker_model
    return await _invoke("reranker", "/v1/rerank", payload)
