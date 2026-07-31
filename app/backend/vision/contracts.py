"""Stable Stage 15 contracts for observation-only visual analysis."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class VisionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VisionErrorCode(StrEnum):
    VISION_DISABLED = "VISION_DISABLED"
    CAPTURE_FAILED = "CAPTURE_FAILED"
    MONITOR_NOT_FOUND = "MONITOR_NOT_FOUND"
    INVALID_REGION = "INVALID_REGION"
    IMAGE_TOO_LARGE = "IMAGE_TOO_LARGE"
    IMAGE_DECODE_FAILED = "IMAGE_DECODE_FAILED"
    TESSERACT_NOT_FOUND = "TESSERACT_NOT_FOUND"
    OCR_LANGUAGE_MISSING = "OCR_LANGUAGE_MISSING"
    OCR_TIMEOUT = "OCR_TIMEOUT"
    EASYOCR_MODEL_MISSING = "EASYOCR_MODEL_MISSING"
    LAYOUT_ANALYSIS_FAILED = "LAYOUT_ANALYSIS_FAILED"


class VisionError(RuntimeError):
    def __init__(self, code: VisionErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class BoundingBox(VisionModel):
    x: int
    y: int
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def area(self) -> int:
        return self.width * self.height


class CaptureRegion(BoundingBox):
    pass


class MonitorDescriptor(VisionModel):
    monitor_id: int = Field(ge=1)
    name: str
    x: int
    y: int
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    is_primary: bool = False
    dpi_scale: float = Field(default=1.0, gt=0)


class PreprocessingOptions(VisionModel):
    grayscale: bool = True
    resize_scale: float = Field(default=1.0, ge=0.25, le=4.0)
    contrast_enhancement: bool = False
    threshold: str = Field(default="none", pattern="^(none|adaptive|otsu)$")
    denoise: bool = False
    sharpen: bool = False
    deskew: bool = False
    morphology: str = Field(default="none", pattern="^(none|open|close|dilate|erode)$")
    edge_detection: bool = False


class OCRTextBlock(VisionModel):
    block_id: str
    text: str
    bounding_box: BoundingBox
    confidence: float = Field(ge=0.0, le=1.0)
    language: str = "eng"
    redacted: bool = False


class TargetDescriptor(VisionModel):
    target_id: str
    target_type: str
    label: str | None = None
    text: str | None = None
    bounding_box: BoundingBox
    center_x: int
    center_y: int
    monitor_id: int | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    parent_id: str | None = None
    children: list[str] = Field(default_factory=list)
    z_order: int = Field(ge=0)
    visible: bool = True
    enabled_guess: bool | None = None
    source: str = "opencv"
    frame_id: str
    captured_at: datetime


class VisualRelationship(VisionModel):
    source_id: str
    target_id: str
    relationship: str
    confidence: float = Field(ge=0.0, le=1.0)


class VisionTimings(VisionModel):
    capture_ms: float = Field(default=0.0, ge=0.0)
    preprocessing_ms: float = Field(default=0.0, ge=0.0)
    ocr_ms: float = Field(default=0.0, ge=0.0)
    layout_ms: float = Field(default=0.0, ge=0.0)
    total_ms: float = Field(default=0.0, ge=0.0)


class AnalysisResult(VisionModel):
    frame_id: str
    captured_at: datetime
    summary: str
    monitor_id: int | None
    image_width: int = Field(gt=0)
    image_height: int = Field(gt=0)
    image_hash: str
    text: str
    text_blocks: list[OCRTextBlock]
    elements: list[TargetDescriptor]
    relationships: list[VisualRelationship]
    warnings: list[str] = Field(default_factory=list)
    timings: VisionTimings
    redaction_applied: bool = False
    preview_png_base64: str | None = None


class CaptureRequest(VisionModel):
    monitor_id: int = Field(default=1, ge=1)
    region: CaptureRegion | None = None
    include_ocr: bool = True
    include_analysis: bool = True
    include_preview: bool = False
    exclude_regions: list[CaptureRegion] = Field(default_factory=list, max_length=32)
    preprocessing: PreprocessingOptions = Field(default_factory=PreprocessingOptions)


class AnalyzeBase64Request(VisionModel):
    image_base64: str = Field(min_length=4)
    mime_type: str = Field(pattern=r"^image/(png|jpeg)$")
    include_preview: bool = False
    include_ocr: bool = True
    preprocessing: PreprocessingOptions = Field(default_factory=PreprocessingOptions)


class RealtimeOptions(VisionModel):
    monitor_id: int = Field(default=1, ge=1)
    fps: float = Field(default=1.0, gt=0.0, le=2.0)
    include_preview: bool = False
    region: CaptureRegion | None = None


class VisionHealth(VisionModel):
    status: str
    enabled: bool
    opencv: str
    screen_capture: str
    capture_permission: str
    tesseract: str
    tesseract_version: str | None
    configured_languages: list[str]
    installed_languages: list[str]
    missing_languages: list[str]
    easyocr: str
    pipeline: str
    debug_storage: str
    capture_active: bool
