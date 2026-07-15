"""Validated Stage 8 gateway to optional local and cloud AI runtimes."""

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.backend.ai.adapters import AdapterUnavailableError, HttpInferenceAdapter, InferenceAdapter
from app.backend.ai.schemas import (
    AudioRequest,
    BatchEmbeddingRequest,
    InferenceRequest,
    ModelStatus,
    RerankRequest,
    ResourceStatus,
    TextRequest,
)
from app.backend.core.config import settings
from app.backend.core.system_log import SystemLog

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])
system_log = SystemLog(__name__)


def _adapter(url: str | None, *, health: bool = False, token: str | None = None) -> HttpInferenceAdapter:
    timeout = settings.ai_health_timeout_seconds if health else settings.ai_request_timeout_seconds
    return HttpInferenceAdapter(url, timeout=timeout, bearer_token=token)


def get_adapters(*, health: bool = False) -> dict[str, InferenceAdapter]:
    """Create stateless adapters; model runtimes remain independently deployable."""
    cloud_token = settings.ai_cloud_gateway_token.get_secret_value() if settings.ai_cloud_gateway_token else None
    return {
        "local": _adapter(settings.ai_local_inference_url, health=health),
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


@router.post("/inference/{provider}")
async def inference(provider: str, request: InferenceRequest) -> Mapping[str, Any]:
    if provider not in {"local", "cloud"}:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown inference provider")
    payload = request.model_dump()
    payload["model"] = request.model or (settings.ai_local_model if provider == "local" else settings.ai_cloud_model)
    return await _invoke(provider, "/v1/inference", payload)


@router.post("/rerank")
async def rerank(request: RerankRequest) -> Mapping[str, Any]:
    payload = request.model_dump()
    payload["model"] = request.model or settings.ai_reranker_model
    return await _invoke("reranker", "/v1/rerank", payload)
