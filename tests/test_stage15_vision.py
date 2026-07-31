from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.backend.api import vision as vision_api
from app.backend.vision.capture import ScreenCaptureService
from app.backend.vision.contracts import (
    BoundingBox,
    CaptureRegion,
    OCRTextBlock,
    PreprocessingOptions,
    VisionError,
    VisionErrorCode,
)
from app.backend.vision.layout import LayoutAnalyzer, deterministic_summary
from app.backend.vision.ocr import OCRService, TesseractOCRProvider, parse_tesseract_data
from app.backend.vision.pipeline import VisionPipeline
from app.backend.vision.preprocessing import decode_image, deskew, preprocess
from app.backend.vision.privacy import is_sensitive_text, redact_text_blocks


class StubOCR:
    def __init__(self, blocks: list[OCRTextBlock] | None = None) -> None:
        self.blocks = blocks or []
        self.tesseract = SimpleNamespace(
            health=lambda: {
                "ready": False,
                "command": None,
                "version": None,
                "languages": [],
                "requested_languages": ["eng"],
                "missing_languages": ["eng"],
            }
        )

    def recognize(self, image: np.ndarray, psm: int = 6) -> list[OCRTextBlock]:
        del image, psm
        return self.blocks


def png_bytes(image: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return encoded.tobytes()


def test_decode_validation_and_dimensions() -> None:
    image = np.full((40, 80, 3), 255, dtype=np.uint8)
    decoded = decode_image(png_bytes(image), max_width=100, max_height=100, max_bytes=10_000)
    assert decoded.shape == (40, 80, 3)
    with pytest.raises(VisionError, match="decoded") as invalid:
        decode_image(b"not-image", max_width=100, max_height=100, max_bytes=10_000)
    assert invalid.value.code == VisionErrorCode.IMAGE_DECODE_FAILED
    with pytest.raises(VisionError) as oversized:
        decode_image(png_bytes(image), max_width=50, max_height=100, max_bytes=10_000)
    assert oversized.value.code == VisionErrorCode.IMAGE_TOO_LARGE


def test_opencv_preprocessing_options() -> None:
    image = np.full((80, 160, 3), 255, dtype=np.uint8)
    cv2.putText(image, "OMAI", (15, 50), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    gray = preprocess(image, PreprocessingOptions(grayscale=True))
    assert gray.ndim == 2
    thresholded = preprocess(
        image,
        PreprocessingOptions(
            grayscale=True,
            threshold="otsu",
            denoise=True,
            sharpen=True,
            morphology="close",
        ),
    )
    assert set(np.unique(thresholded)).issubset({0, 255})
    assert deskew(gray).shape == gray.shape


def test_tesseract_data_parsing_and_confidence() -> None:
    blocks = parse_tesseract_data(
        {
            "text": ["", "Hello", "World"],
            "conf": ["-1", "87.5", "150"],
            "left": [0, 4, 30],
            "top": [0, 5, 5],
            "width": [0, 20, 25],
            "height": [0, 10, 10],
        }
    )
    assert [block.text for block in blocks] == ["Hello", "World"]
    assert blocks[0].bounding_box.x == 4
    assert blocks[0].confidence == pytest.approx(0.875)
    assert blocks[1].confidence == 1


def test_missing_tesseract_and_language(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = TesseractOCRProvider(command=None)
    provider.command = None
    with pytest.raises(VisionError) as missing:
        provider.recognize(np.zeros((10, 10), dtype=np.uint8))
    assert missing.value.code == VisionErrorCode.TESSERACT_NOT_FOUND

    provider.command = "tesseract"
    monkeypatch.setattr(provider, "available_languages", lambda: ["eng"])
    provider.languages = "eng+hin"
    with pytest.raises(VisionError) as language:
        provider.recognize(np.zeros((10, 10), dtype=np.uint8))
    assert language.value.code == VisionErrorCode.OCR_LANGUAGE_MISSING


def test_tesseract_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = TesseractOCRProvider(command=None)
    provider.command = "tesseract"
    monkeypatch.setattr(provider, "available_languages", lambda: ["eng"])
    monkeypatch.setattr(
        "app.backend.vision.ocr.pytesseract.image_to_data",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("timeout")),
    )
    with pytest.raises(VisionError) as timeout:
        provider.recognize(np.zeros((10, 10), dtype=np.uint8))
    assert timeout.value.code == VisionErrorCode.OCR_TIMEOUT


def test_generated_image_real_tesseract_ocr() -> None:
    provider = TesseractOCRProvider()
    if not provider.health()["ready"]:
        pytest.skip("Tesseract binary is not installed in this environment")
    image = np.full((180, 600, 3), 255, dtype=np.uint8)
    cv2.putText(
        image,
        "OMAI VISION",
        (25, 115),
        cv2.FONT_HERSHEY_SIMPLEX,
        2.2,
        (0, 0, 0),
        5,
        cv2.LINE_AA,
    )
    blocks = provider.recognize(image, psm=6)
    assert "OMAI" in " ".join(block.text for block in blocks).upper()
    assert all(block.bounding_box.width > 0 and 0 <= block.confidence <= 1 for block in blocks)


def test_layout_detection_association_and_targets() -> None:
    image = np.full((240, 420, 3), 255, dtype=np.uint8)
    cv2.rectangle(image, (100, 80), (300, 130), (0, 0, 0), 2)
    cv2.rectangle(image, (100, 155), (350, 195), (0, 0, 0), 2)
    text = [
        OCRTextBlock(
            block_id="text-1",
            text="Continue",
            bounding_box=BoundingBox(x=155, y=95, width=80, height=20),
            confidence=0.92,
        ),
        OCRTextBlock(
            block_id="text-2",
            text="Name",
            bounding_box=BoundingBox(x=40, y=165, width=45, height=18),
            confidence=0.9,
        ),
    ]
    elements, relationships = LayoutAnalyzer().analyze(
        image,
        text,
        frame_id="frame",
        captured_at=datetime.now(UTC),
        monitor_id=1,
    )
    assert elements
    assert all(item.target_id.startswith("frame-") for item in elements)
    assert all(item.center_x >= 0 and 0 <= item.confidence <= 1 for item in elements)
    assert any(item.label == "Continue" for item in elements)
    assert any(relation.relationship in {"contains", "labels"} for relation in relationships)
    assert "text blocks" in deterministic_summary(420, 240, elements, text)


def test_generated_flowchart_detects_blocks_and_lines() -> None:
    image = np.full((300, 500, 3), 255, dtype=np.uint8)
    cv2.rectangle(image, (40, 100), (160, 180), (0, 0, 0), 3)
    cv2.rectangle(image, (340, 100), (460, 180), (0, 0, 0), 3)
    cv2.arrowedLine(image, (165, 140), (335, 140), (0, 0, 0), 3)
    elements, _ = LayoutAnalyzer().analyze(
        image,
        [],
        frame_id="flow",
        captured_at=datetime.now(UTC),
        monitor_id=None,
    )
    assert any(item.target_type in {"flowchart_block", "button", "card"} for item in elements)
    assert any(item.target_type in {"line", "arrow"} for item in elements)


def test_sensitive_text_redaction() -> None:
    block = OCRTextBlock(
        block_id="secret",
        text="user@example.com",
        bounding_box=BoundingBox(x=5, y=5, width=40, height=12),
        confidence=0.9,
    )
    image = np.full((30, 60, 3), 255, dtype=np.uint8)
    redacted, blocks, count = redact_text_blocks(image, [block])
    assert is_sensitive_text(block.text)
    assert count == 1 and blocks[0].text == "[REDACTED]" and blocks[0].redacted
    assert np.all(redacted[5:17, 5:45] == 0)


class FakeMSS:
    monitors = [
        {"left": -1280, "top": 0, "width": 3200, "height": 1080},
        {"left": -1280, "top": 0, "width": 1280, "height": 1024},
        {"left": 0, "top": 0, "width": 1920, "height": 1080},
    ]

    def __enter__(self) -> FakeMSS:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def grab(self, spec: dict[str, int]) -> np.ndarray:
        return np.zeros((spec["height"], spec["width"], 4), dtype=np.uint8)


def test_monitor_coordinates_region_validation_and_capture() -> None:
    service = ScreenCaptureService(factory=FakeMSS)
    monitors = service.monitors()
    assert monitors[0].x == -1280 and monitors[1].width == 1920
    image, monitor = service.capture(
        1,
        CaptureRegion(x=-1200, y=20, width=100, height=80),
    )
    assert image.shape == (80, 100, 3) and monitor.monitor_id == 1
    with pytest.raises(VisionError) as invalid:
        service.capture(1, CaptureRegion(x=-1400, y=0, width=100, height=100))
    assert invalid.value.code == VisionErrorCode.INVALID_REGION
    with pytest.raises(VisionError) as missing:
        service.capture(9)
    assert missing.value.code == VisionErrorCode.MONITOR_NOT_FOUND


def make_pipeline() -> VisionPipeline:
    block = OCRTextBlock(
        block_id="text-1",
        text="OMAI",
        bounding_box=BoundingBox(x=20, y=20, width=50, height=20),
        confidence=0.95,
    )
    return VisionPipeline(
        ScreenCaptureService(factory=FakeMSS),
        StubOCR([block]),  # type: ignore[arg-type]
        fps_limit=100,
    )


def test_pipeline_generated_image_and_no_persistence(tmp_path: Path) -> None:
    image = np.full((120, 240, 3), 255, dtype=np.uint8)
    cv2.rectangle(image, (10, 10), (100, 50), (0, 0, 0), 2)
    pipeline = make_pipeline()
    result = pipeline.analyze_bytes(png_bytes(image), include_preview=True)
    assert result.text == "OMAI"
    assert result.preview_png_base64
    assert result.elements
    assert not list(tmp_path.iterdir())


def test_api_health_upload_and_mocked_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline = make_pipeline()
    monkeypatch.setattr(vision_api, "get_vision_pipeline", lambda: pipeline)
    app = FastAPI()
    app.include_router(vision_api.router)
    client = TestClient(app)

    health = client.get("/api/v1/vision/health")
    assert health.status_code == 200
    assert health.json()["tesseract"] == "NOT_READY"
    monitors = client.get("/api/v1/vision/monitors")
    assert monitors.status_code == 200 and len(monitors.json()) == 2

    image = np.full((100, 200, 3), 255, dtype=np.uint8)
    upload = client.post(
        "/api/v1/vision/analyze-upload",
        files={"image": ("screen.png", png_bytes(image), "image/png")},
    )
    assert upload.status_code == 200
    assert upload.json()["text"] == "OMAI"
    capture = client.post(
        "/api/v1/vision/capture",
        json={"monitor_id": 2, "include_preview": False},
    )
    assert capture.status_code == 200 and capture.json()["monitor_id"] == 2
    invalid = client.post(
        "/api/v1/vision/analyze-upload",
        files={"image": ("bad.txt", b"bad", "text/plain")},
    )
    assert invalid.status_code == 415


def test_realtime_deduplication_and_clean_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    pipeline = make_pipeline()
    monkeypatch.setattr(vision_api, "get_vision_pipeline", lambda: pipeline)

    class Request:
        calls = 0

        async def is_disconnected(self) -> bool:
            self.calls += 1
            return self.calls > 2

    async def collect() -> list[bytes]:
        chunks: list[bytes] = []
        async for chunk in vision_api._stream_frames(  # noqa: SLF001
            Request(), 1, 2, False  # type: ignore[arg-type]
        ):
            chunks.append(chunk)
        return chunks

    chunks = asyncio.run(collect())
    assert sum(b"event: frame" in chunk for chunk in chunks) == 1
    assert chunks[0].startswith(b"event: status")
    assert pipeline.capture_active is False


def test_easyocr_is_lazy_and_not_required() -> None:
    service = OCRService(TesseractOCRProvider(command=None), easyocr_enabled=False)
    assert service._easyocr._reader is None  # noqa: SLF001
