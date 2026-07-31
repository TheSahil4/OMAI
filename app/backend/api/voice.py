"""Binary local voice transcription, synthesis, state, and health API."""

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import uuid4

import httpx
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse

from app.backend.core.config import settings
from app.backend.runtime.bootstrap import get_runtime_manager
from app.backend.runtime.contracts import PrivacyClassification, RuntimeGenerationRequest
from app.backend.voice.bootstrap import get_voice_pipeline
from app.backend.voice.contracts import (
    TranscriptionResult,
    VoiceConfiguration,
    VoiceHealth,
    VoiceSessionRequest,
    VoiceState,
)
from app.backend.voice.conversation_bootstrap import get_conversation_manager

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


async def _daemon_request(method: str, path: str, *, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
    if not settings.voice_daemon_enabled:
        raise HTTPException(status_code=503, detail="voice daemon integration is disabled")
    url = f"{settings.voice_daemon_url.rstrip('/')}{path}"
    try:
        async with httpx.AsyncClient(timeout=settings.voice_daemon_timeout_seconds) as client:
            response = await client.request(method, url, json=json_body)
            response.raise_for_status()
            return dict(response.json())
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=exc.response.status_code, detail=exc.response.text) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"voice daemon unavailable: {exc}") from exc


async def _daemon_events() -> AsyncIterator[bytes]:
    if not settings.voice_daemon_enabled:
        yield b'event: error\ndata: {"error":"voice daemon integration is disabled"}\n\n'
        return
    url = f"{settings.voice_daemon_url.rstrip('/')}/events"
    try:
        async with httpx.AsyncClient(timeout=None) as client, client.stream("GET", url) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                yield chunk
    except httpx.HTTPError as exc:
        payload = json.dumps({"error": f"voice daemon unavailable: {exc}"})
        yield f"event: error\ndata: {payload}\n\n".encode()


@router.get("/health", response_model=VoiceHealth)
async def health() -> VoiceHealth:
    return get_voice_pipeline().health()


@router.get("/conversation/analytics")
async def conversation_analytics() -> dict[str, float | int]:
    """Return bounded, content-free metrics for local voice optimization."""
    return get_conversation_manager().analytics.snapshot()


@router.get("/daemon/status")
async def daemon_status() -> dict[str, Any]:
    payload = await _daemon_request("GET", "/status")
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            response = await client.get("http://127.0.0.1:8016/health/status")
            response.raise_for_status()
            supervisor = response.json()
        if isinstance(supervisor, dict):
            payload["supervisor"] = str(supervisor.get("supervisor", "UNKNOWN"))
            services = supervisor.get("services")
            if isinstance(services, dict):
                payload["supervisor_services"] = services
    except (httpx.HTTPError, ValueError):
        payload["supervisor"] = "UNAVAILABLE"
    return payload


@router.get("/daemon/devices")
async def daemon_devices() -> dict[str, Any]:
    return await _daemon_request("GET", "/devices")


@router.get("/daemon/diagnostics")
async def daemon_diagnostics() -> dict[str, Any]:
    return await _daemon_request("GET", "/diagnostics")


@router.get("/daemon/events")
async def daemon_events() -> StreamingResponse:
    return StreamingResponse(_daemon_events(), media_type="text/event-stream")


@router.post("/daemon/control")
async def daemon_control(request: dict[str, Any]) -> dict[str, Any]:
    command = request.get("command")
    if not isinstance(command, str) or not command:
        raise HTTPException(status_code=422, detail="command is required")
    return await _daemon_request("POST", "/control", json_body=request)


@router.post("/daemon/speak")
async def daemon_speak(request: dict[str, Any]) -> dict[str, Any]:
    text = request.get("text")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(status_code=422, detail="text is required")
    return await _daemon_request("POST", "/speak", json_body=request)


@router.post("/warmup")
async def warmup() -> dict[str, bool]:
    try:
        voice_ready = await get_voice_pipeline().warmup()
        manager = get_runtime_manager()
        await manager.ensure_model_ready("ollama", settings.ai_local_model)
        result = await manager.dispatch(
            "ollama",
            RuntimeGenerationRequest(
                request_id=f"voice-warmup-{uuid4()}",
                model_id=settings.ai_local_model,
                prompt="Reply ready.",
                max_tokens=1,
                timeout_ms=settings.runtime_ollama_request_timeout_ms,
                metadata={"source": "voice-chat", "warmup": True},
                privacy_classification=PrivacyClassification.PRIVATE,
            ),
        )
        return {"ready": voice_ready and result.status == "COMPLETED"}
    except (httpx.HTTPError, OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/transcribe", response_model=TranscriptionResult)
async def transcribe(
    audio: Annotated[UploadFile, File()], language: Annotated[str, Form()] = "auto"
) -> TranscriptionResult:
    if audio.content_type not in {"audio/wav", "audio/webm", "audio/ogg", "audio/mpeg", "audio/mp4"}:
        raise HTTPException(status_code=415, detail="unsupported audio content type")
    try:
        return await get_voice_pipeline().transcribe(await audio.read(), language)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/synthesize")
async def synthesize(
    text: str = Form(min_length=1, max_length=4_000),
    voice: str | None = Form(default=None),
    speed: float = Form(default=1.0, ge=0.75, le=1.5),
    request_id: str | None = Form(default=None, max_length=128),
    interaction_id: str | None = Form(default=None, max_length=128),
) -> Response:
    try:
        result = await get_voice_pipeline().synthesize(text, voice, speed)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not result.audio:
        raise HTTPException(status_code=502, detail="voice worker returned empty audio")
    duration = max(0.0, (len(result.audio) - 44) / (result.sample_rate * 2))
    headers = {
        "X-Sample-Rate": str(result.sample_rate),
        "X-Audio-Duration": f"{duration:.3f}",
        "X-Voice": voice or "af_heart",
    }
    if request_id:
        headers["X-Request-ID"] = request_id
    if interaction_id:
        headers["X-Interaction-ID"] = interaction_id
    return Response(content=result.audio, media_type=result.content_type, headers=headers)


@router.post("/cancel")
async def cancel() -> dict[str, bool]:
    return {"cancelled": await get_voice_pipeline().cancel()}


@router.post("/wake")
async def wake(audio: Annotated[UploadFile, File()]) -> dict[str, object]:
    try:
        return await get_voice_pipeline().analyze_audio("wake", await audio.read())
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/vad")
async def vad(audio: Annotated[UploadFile, File()]) -> dict[str, object]:
    try:
        return await get_voice_pipeline().analyze_audio("vad", await audio.read())
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/session")
async def session(request: VoiceSessionRequest) -> dict[str, str | bool]:
    pipeline = get_voice_pipeline()
    pipeline.session.state = VoiceState.IDLE if request.enabled else VoiceState.DISABLED
    return {"session_id": request.session_id, "enabled": request.enabled, "state": pipeline.session.state.value}


@router.get("/configuration", response_model=VoiceConfiguration)
async def configuration() -> VoiceConfiguration:
    pipeline = get_voice_pipeline()
    return VoiceConfiguration(
        wake_word_enabled=pipeline.health().wake_word == "READY",
        wake_word_phrase=pipeline.settings.voice_wakeword_phrase,
        wake_word_threshold=pipeline.settings.voice_wakeword_threshold,
        tts_voice=pipeline.settings.voice_kokoro_voice,
    )
