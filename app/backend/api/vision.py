from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Never, ParamSpec, TypeVar

import cv2
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import StreamingResponse

from app.backend.core.config import settings
from app.backend.vision.bootstrap import get_vision_pipeline
from app.backend.vision.contracts import (
    AnalysisResult,
    AnalyzeBase64Request,
    CaptureRequest,
    MonitorDescriptor,
    VisionError,
    VisionHealth,
)

router = APIRouter(prefix="/api/v1/vision", tags=["vision"])
_IMAGE_TYPES = {"image/png", "image/jpeg"}
P = ParamSpec("P")
T = TypeVar("T")


def require_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(status_code=403, detail="Vision APIs are local-only.")


LocalOnly = Annotated[None, Depends(require_local)]


def _raise_http(exc: VisionError) -> Never:
    status = 413 if exc.code.value == "IMAGE_TOO_LARGE" else 400
    if exc.code.value in {"TESSERACT_NOT_FOUND", "OCR_LANGUAGE_MISSING"}:
        status = 503
    raise HTTPException(
        status_code=status,
        detail={"code": exc.code.value, "message": str(exc)},
    ) from exc


async def _with_timeout(
    function: Callable[P, T],
    *args: P.args,
    **kwargs: P.kwargs,
) -> T:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(function, *args, **kwargs),
            timeout=settings.vision_request_timeout_seconds,
        )
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail={"code": "OCR_TIMEOUT", "message": "Vision request timed out."},
        ) from exc


async def _read_upload(image: UploadFile) -> bytes:
    if image.content_type not in _IMAGE_TYPES:
        raise HTTPException(status_code=415, detail="Only PNG and JPEG images are supported.")
    data = await image.read(settings.vision_max_upload_bytes + 1)
    if len(data) > settings.vision_max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail={"code": "IMAGE_TOO_LARGE", "message": "Uploaded image is too large."},
        )
    return data


@router.get("/health", response_model=VisionHealth)
async def health(_: LocalOnly) -> VisionHealth:
    pipeline = get_vision_pipeline()
    tesseract = pipeline.ocr_service.tesseract.health()
    capture_status = "UNAVAILABLE"
    capture_permission = "UNKNOWN"
    try:
        monitors = await asyncio.to_thread(pipeline.capture_service.monitors)
        capture_status = "READY" if monitors else "UNAVAILABLE"
        capture_permission = "AVAILABLE" if monitors else "UNAVAILABLE"
    except VisionError:
        capture_permission = "DENIED_OR_UNAVAILABLE"
    configured = list(tesseract["requested_languages"])
    installed = list(tesseract["languages"])
    missing = list(tesseract["missing_languages"])
    return VisionHealth(
        status="READY" if pipeline.enabled and capture_status == "READY" else "DEGRADED",
        enabled=pipeline.enabled,
        opencv=f"READY ({cv2.__version__})",
        screen_capture=capture_status,
        capture_permission=capture_permission,
        tesseract="READY" if tesseract["ready"] else "NOT_READY",
        tesseract_version=tesseract["version"],
        configured_languages=configured,
        installed_languages=installed,
        missing_languages=missing,
        easyocr="ENABLED_LAZY" if settings.vision_easyocr_enabled else "DISABLED",
        pipeline="READY" if pipeline.enabled else "DISABLED",
        debug_storage="ENABLED" if settings.vision_store_debug_images else "DISABLED",
        capture_active=pipeline.capture_active,
    )


@router.get("/monitors", response_model=list[MonitorDescriptor])
async def monitors(_: LocalOnly) -> list[MonitorDescriptor]:
    try:
        return await asyncio.to_thread(get_vision_pipeline().capture_service.monitors)
    except VisionError as exc:
        _raise_http(exc)


@router.post("/capture", response_model=AnalysisResult)
async def capture(request: CaptureRequest, _: LocalOnly) -> AnalysisResult:
    pipeline = get_vision_pipeline()
    started = time.perf_counter()
    try:
        image, monitor_id = await _with_timeout(
            pipeline.capture,
            request.monitor_id,
            request.region,
            exclude_regions=request.exclude_regions,
        )
        capture_ms = (time.perf_counter() - started) * 1000
        return await _with_timeout(
            pipeline.analyze_image,
            image,
            monitor_id=monitor_id,
            include_ocr=request.include_ocr,
            include_analysis=request.include_analysis,
            include_preview=request.include_preview,
            preprocessing=request.preprocessing,
            capture_ms=capture_ms,
        )
    except VisionError as exc:
        _raise_http(exc)


@router.post("/analyze", response_model=AnalysisResult)
async def analyze(request: AnalyzeBase64Request, _: LocalOnly) -> AnalysisResult:
    try:
        data = base64.b64decode(request.image_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "IMAGE_DECODE_FAILED", "message": "Invalid base64 image."},
        ) from exc
    try:
        return await _with_timeout(
            get_vision_pipeline().analyze_bytes,
            data,
            include_ocr=request.include_ocr,
            include_preview=request.include_preview,
            preprocessing=request.preprocessing,
        )
    except VisionError as exc:
        _raise_http(exc)


@router.post("/ocr", response_model=AnalysisResult)
async def ocr(image: Annotated[UploadFile, File()], _: LocalOnly) -> AnalysisResult:
    data = await _read_upload(image)
    try:
        return await _with_timeout(
            get_vision_pipeline().analyze_bytes,
            data,
            include_ocr=True,
            include_analysis=False,
        )
    except VisionError as exc:
        _raise_http(exc)


@router.post("/analyze-upload", response_model=AnalysisResult)
async def analyze_upload(
    image: Annotated[UploadFile, File()],
    _: LocalOnly,
    include_preview: bool = True,
    include_ocr: bool = True,
) -> AnalysisResult:
    data = await _read_upload(image)
    try:
        return await _with_timeout(
            get_vision_pipeline().analyze_bytes,
            data,
            include_ocr=include_ocr,
            include_preview=include_preview,
        )
    except VisionError as exc:
        _raise_http(exc)


async def _stream_frames(
    request: Request,
    monitor_id: int,
    fps: float,
    include_preview: bool,
) -> AsyncIterator[bytes]:
    pipeline = get_vision_pipeline()
    interval = 1 / min(fps, settings.vision_capture_fps_limit)
    previous_hash: str | None = None
    pipeline.begin_capture_session()
    try:
        yield b'event: status\ndata: {"capture_active":true}\n\n'
        while not await request.is_disconnected() and pipeline.enabled:
            loop_started = time.monotonic()
            try:
                image, selected_monitor = await asyncio.to_thread(
                    pipeline.capture,
                    monitor_id,
                )
                digest = hashlib.sha256(image.tobytes()).hexdigest()
                if digest != previous_hash:
                    result = await asyncio.to_thread(
                        pipeline.analyze_image,
                        image,
                        monitor_id=selected_monitor,
                        include_preview=include_preview,
                    )
                    previous_hash = digest
                    payload = result.model_dump_json()
                    yield f"event: frame\ndata: {payload}\n\n".encode()
            except VisionError as exc:
                payload = json.dumps({"code": exc.code.value, "message": str(exc)})
                yield f"event: error\ndata: {payload}\n\n".encode()
                return
            remaining = interval - (time.monotonic() - loop_started)
            if remaining > 0:
                await asyncio.sleep(remaining)
    finally:
        pipeline.end_capture_session()


@router.get("/stream")
async def stream(
    request: Request,
    _: LocalOnly,
    monitor_id: int = Query(default=1, ge=1),
    fps: float = Query(default=1.0, gt=0, le=2),
    include_preview: bool = False,
) -> StreamingResponse:
    return StreamingResponse(
        _stream_frames(request, monitor_id, fps, include_preview),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
