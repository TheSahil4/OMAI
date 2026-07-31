from __future__ import annotations

import base64
import hashlib
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

import cv2
import numpy as np

from app.backend.core.system_log import SystemLog

from .capture import ScreenCaptureService
from .contracts import (
    AnalysisResult,
    CaptureRegion,
    PreprocessingOptions,
    TargetDescriptor,
    VisionError,
    VisionErrorCode,
    VisionTimings,
    VisualRelationship,
)
from .layout import LayoutAnalyzer, deterministic_summary
from .ocr import OCRService
from .preprocessing import decode_image, preprocess
from .privacy import redact_text_blocks

system_log = SystemLog(__name__)


class VisionPipeline:
    def __init__(
        self,
        capture: ScreenCaptureService,
        ocr: OCRService,
        *,
        enabled: bool = True,
        max_width: int = 3840,
        max_height: int = 2160,
        max_upload_bytes: int = 15_000_000,
        redact_sensitive: bool = True,
        fps_limit: float = 2.0,
        store_debug_images: bool = False,
        debug_directory: Path = Path(".data/vision-debug"),
    ) -> None:
        self.capture_service = capture
        self.ocr_service = ocr
        self.layout = LayoutAnalyzer()
        self.enabled = enabled
        self.max_width = max_width
        self.max_height = max_height
        self.max_upload_bytes = max_upload_bytes
        self.redact_sensitive = redact_sensitive
        self.fps_limit = fps_limit
        self.store_debug_images = store_debug_images
        self.debug_directory = debug_directory
        self._active_captures = 0
        self._active_lock = Lock()
        self._capture_lock = Lock()
        self._last_capture_at = 0.0

    @property
    def capture_active(self) -> bool:
        with self._active_lock:
            return self._active_captures > 0

    def begin_capture_session(self) -> None:
        with self._active_lock:
            self._active_captures += 1

    def end_capture_session(self) -> None:
        with self._active_lock:
            self._active_captures = max(0, self._active_captures - 1)

    def decode(self, data: bytes) -> np.ndarray:
        return decode_image(
            data,
            max_width=self.max_width,
            max_height=self.max_height,
            max_bytes=self.max_upload_bytes,
        )

    def capture(
        self,
        monitor_id: int,
        region: CaptureRegion | None = None,
        *,
        exclude_regions: list[CaptureRegion] | None = None,
    ) -> tuple[np.ndarray, int]:
        if not self.enabled:
            raise VisionError(VisionErrorCode.VISION_DISABLED, "Vision is disabled.")
        with self._capture_lock:
            elapsed = time.monotonic() - self._last_capture_at
            minimum_interval = 1 / self.fps_limit
            if elapsed < minimum_interval:
                time.sleep(minimum_interval - elapsed)
            self.begin_capture_session()
            try:
                image, monitor = self.capture_service.capture(
                    monitor_id,
                    region,
                    with_cursor=False,
                    exclude_regions=exclude_regions,
                )
                self._last_capture_at = time.monotonic()
                return image, monitor.monitor_id
            finally:
                self.end_capture_session()

    def analyze_bytes(
        self,
        data: bytes,
        *,
        include_ocr: bool = True,
        include_analysis: bool = True,
        include_preview: bool = False,
        preprocessing: PreprocessingOptions | None = None,
    ) -> AnalysisResult:
        return self.analyze_image(
            self.decode(data),
            include_ocr=include_ocr,
            include_analysis=include_analysis,
            include_preview=include_preview,
            preprocessing=preprocessing,
        )

    def analyze_image(
        self,
        image: np.ndarray,
        *,
        monitor_id: int | None = None,
        include_ocr: bool = True,
        include_analysis: bool = True,
        include_preview: bool = False,
        preprocessing: PreprocessingOptions | None = None,
        capture_ms: float = 0.0,
    ) -> AnalysisResult:
        if not self.enabled:
            raise VisionError(VisionErrorCode.VISION_DISABLED, "Vision is disabled.")
        started = time.perf_counter()
        height, width = image.shape[:2]
        if width > self.max_width or height > self.max_height:
            raise VisionError(VisionErrorCode.IMAGE_TOO_LARGE, "Image dimensions exceed limits.")
        frame_id = str(uuid4())
        captured_at = datetime.now(UTC)
        image_hash = hashlib.sha256(image.tobytes()).hexdigest()
        preprocess_started = time.perf_counter()
        prepared = preprocess(image, preprocessing or PreprocessingOptions())
        preprocessing_ms = (time.perf_counter() - preprocess_started) * 1000

        warnings: list[str] = []
        ocr_started = time.perf_counter()
        text_blocks = []
        if include_ocr:
            try:
                text_blocks = self.ocr_service.recognize(prepared)
            except VisionError as exc:
                warnings.append(f"{exc.code}: {exc}")
        ocr_ms = (time.perf_counter() - ocr_started) * 1000

        preview_image = image
        redaction_count = 0
        if self.redact_sensitive and text_blocks:
            preview_image, text_blocks, redaction_count = redact_text_blocks(image, text_blocks)

        layout_started = time.perf_counter()
        elements: list[TargetDescriptor] = []
        relationships: list[VisualRelationship] = []
        if include_analysis:
            try:
                elements, relationships = self.layout.analyze(
                    image,
                    text_blocks,
                    frame_id=frame_id,
                    captured_at=captured_at,
                    monitor_id=monitor_id,
                )
            except cv2.error as exc:
                raise VisionError(
                    VisionErrorCode.LAYOUT_ANALYSIS_FAILED,
                    "OpenCV layout analysis failed.",
                ) from exc
        layout_ms = (time.perf_counter() - layout_started) * 1000
        preview = None
        if include_preview:
            encoded, buffer = cv2.imencode(".png", preview_image)
            if encoded:
                preview = base64.b64encode(buffer).decode("ascii")
        if self.store_debug_images:
            self.debug_directory.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(self.debug_directory / f"{frame_id}.png"), preview_image)
        result = AnalysisResult(
            frame_id=frame_id,
            captured_at=captured_at,
            summary=deterministic_summary(width, height, elements, text_blocks),
            monitor_id=monitor_id,
            image_width=width,
            image_height=height,
            image_hash=image_hash,
            text=" ".join(block.text for block in text_blocks),
            text_blocks=text_blocks,
            elements=elements,
            relationships=relationships,
            warnings=warnings,
            timings=VisionTimings(
                capture_ms=capture_ms,
                preprocessing_ms=preprocessing_ms,
                ocr_ms=ocr_ms,
                layout_ms=layout_ms,
                total_ms=(time.perf_counter() - started) * 1000 + capture_ms,
            ),
            redaction_applied=redaction_count > 0,
            preview_png_base64=preview,
        )
        system_log.event(
            "vision_frame_analyzed",
            metadata={
                "frame_id": frame_id,
                "monitor_id": monitor_id,
                "capture_ms": capture_ms,
                "preprocessing_ms": preprocessing_ms,
                "ocr_ms": ocr_ms,
                "layout_ms": layout_ms,
                "text_blocks": len(text_blocks),
                "visual_regions": len(elements),
                "redaction_applied": result.redaction_applied,
            },
        )
        return result
