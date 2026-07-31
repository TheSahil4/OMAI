from __future__ import annotations

from functools import lru_cache

from app.backend.core.config import settings

from .capture import ScreenCaptureService
from .ocr import OCRService, TesseractOCRProvider
from .pipeline import VisionPipeline


@lru_cache(maxsize=1)
def get_vision_pipeline() -> VisionPipeline:
    tesseract = TesseractOCRProvider(
        command=settings.vision_tesseract_cmd,
        languages=settings.vision_ocr_languages,
        timeout_seconds=settings.vision_ocr_timeout_seconds,
    )
    ocr = OCRService(
        tesseract,
        provider=settings.vision_ocr_provider,
        easyocr_enabled=settings.vision_easyocr_enabled,
        easyocr_languages=[
            value.strip()
            for value in settings.vision_easyocr_languages.split(",")
            if value.strip()
        ],
        easyocr_gpu=settings.vision_easyocr_gpu,
    )
    return VisionPipeline(
        ScreenCaptureService(),
        ocr,
        enabled=settings.vision_enabled,
        max_width=settings.vision_max_image_width,
        max_height=settings.vision_max_image_height,
        max_upload_bytes=settings.vision_max_upload_bytes,
        redact_sensitive=settings.vision_redact_sensitive_text,
        fps_limit=settings.vision_capture_fps_limit,
        store_debug_images=settings.vision_store_debug_images,
        debug_directory=settings.vision_debug_directory,
    )
