from __future__ import annotations

import os
import shutil
from contextlib import suppress
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Any

import cv2
import numpy as np
import pytesseract  # type: ignore[import-untyped]
from pytesseract import Output

from .contracts import BoundingBox, OCRTextBlock, VisionError, VisionErrorCode

_WINDOWS_PATHS = (
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
)


class TesseractOCRProvider:
    def __init__(
        self,
        command: str | None = None,
        languages: str = "eng",
        timeout_seconds: float = 20,
    ) -> None:
        self.command = self._find_command(command)
        self.languages = languages
        self.timeout_seconds = timeout_seconds
        if self.command:
            pytesseract.pytesseract.tesseract_cmd = self.command

    @staticmethod
    def _find_command(configured: str | None = None) -> str | None:
        candidate = configured or os.getenv("VISION_TESSERACT_CMD")
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
        on_path = shutil.which("tesseract")
        if on_path:
            return on_path
        return next((str(path) for path in _WINDOWS_PATHS if path.is_file()), None)

    def available_languages(self) -> list[str]:
        if not self.command:
            return []
        try:
            return sorted(pytesseract.get_languages(config=""))
        except (pytesseract.TesseractError, OSError):
            return []

    def health(self) -> dict[str, Any]:
        languages = self.available_languages()
        requested = [value for value in self.languages.split("+") if value]
        missing = [value for value in requested if value not in languages]
        version: str | None = None
        if self.command:
            with suppress(pytesseract.TesseractError, OSError):
                version = str(pytesseract.get_tesseract_version())
        return {
            "ready": bool(self.command and languages and not missing),
            "command": self.command,
            "version": version,
            "languages": languages,
            "requested_languages": requested,
            "missing_languages": missing,
        }

    def recognize(self, image: np.ndarray, psm: int = 6) -> list[OCRTextBlock]:
        if not self.command:
            raise VisionError(
                VisionErrorCode.TESSERACT_NOT_FOUND,
                "Tesseract was not found. Install it or set VISION_TESSERACT_CMD.",
            )
        requested = [value for value in self.languages.split("+") if value]
        missing = [value for value in requested if value not in self.available_languages()]
        if missing:
            raise VisionError(
                VisionErrorCode.OCR_LANGUAGE_MISSING,
                f"Missing Tesseract language packs: {', '.join(missing)}",
            )
        try:
            data = pytesseract.image_to_data(
                image,
                lang=self.languages,
                config=f"--psm {psm}",
                output_type=Output.DICT,
                timeout=self.timeout_seconds,
            )
        except RuntimeError as exc:
            raise VisionError(VisionErrorCode.OCR_TIMEOUT, "Tesseract OCR timed out.") from exc
        except pytesseract.TesseractError as exc:
            raise VisionError(VisionErrorCode.IMAGE_DECODE_FAILED, "Tesseract OCR failed.") from exc
        return parse_tesseract_data(data)


def parse_tesseract_data(data: dict[str, list[Any]]) -> list[OCRTextBlock]:
    blocks: list[OCRTextBlock] = []
    for index, raw_text in enumerate(data.get("text", [])):
        text = str(raw_text).strip()
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            confidence = -1
        if not text or confidence < 0:
            continue
        box = BoundingBox(
            x=max(0, int(data["left"][index])),
            y=max(0, int(data["top"][index])),
            width=max(1, int(data["width"][index])),
            height=max(1, int(data["height"][index])),
        )
        blocks.append(
            OCRTextBlock(
                block_id=f"text-{len(blocks) + 1}",
                text=text,
                bounding_box=box,
                confidence=max(0.0, min(1.0, confidence / 100.0)),
            )
        )
    return blocks


class EasyOCRProvider:
    def __init__(self, languages: list[str], gpu: bool = False) -> None:
        self.languages = languages
        self.gpu = gpu
        self._reader: Any = None
        self._lock = Lock()

    def _get_reader(self) -> Any:
        if self._reader is not None:
            return self._reader
        with self._lock:
            if self._reader is not None:
                return self._reader
            try:
                easyocr = import_module("easyocr")
            except ImportError as exc:
                raise VisionError(
                    VisionErrorCode.EASYOCR_MODEL_MISSING,
                    "EasyOCR is not installed; fallback remains unavailable.",
                ) from exc
            try:
                self._reader = easyocr.Reader(
                    self.languages,
                    gpu=self.gpu,
                    download_enabled=False,
                )
            except Exception as exc:
                raise VisionError(
                    VisionErrorCode.EASYOCR_MODEL_MISSING,
                    "EasyOCR models are missing and automatic download is disabled.",
                ) from exc
        return self._reader

    def recognize(self, image: np.ndarray, psm: int = 6) -> list[OCRTextBlock]:
        del psm
        results = self._get_reader().readtext(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        blocks: list[OCRTextBlock] = []
        for polygon, text, confidence in results:
            x, y, width, height = cv2.boundingRect(np.asarray(polygon, dtype=np.int32))
            blocks.append(
                OCRTextBlock(
                    block_id=f"text-{len(blocks) + 1}",
                    text=str(text).strip(),
                    bounding_box=BoundingBox(x=x, y=y, width=width, height=height),
                    confidence=max(0.0, min(1.0, float(confidence))),
                )
            )
        return blocks


class OCRService:
    def __init__(
        self,
        tesseract: TesseractOCRProvider,
        provider: str = "tesseract",
        easyocr_enabled: bool = False,
        easyocr_languages: list[str] | None = None,
        easyocr_gpu: bool = False,
        fallback_threshold: float = 0.35,
    ) -> None:
        self.tesseract = tesseract
        self.provider = provider
        self.easyocr_enabled = easyocr_enabled
        self.fallback_threshold = fallback_threshold
        self._easyocr = EasyOCRProvider(easyocr_languages or ["en"], easyocr_gpu)

    def recognize(self, image: np.ndarray, psm: int = 6) -> list[OCRTextBlock]:
        if self.provider == "easyocr":
            if not self.easyocr_enabled:
                raise VisionError(
                    VisionErrorCode.EASYOCR_MODEL_MISSING,
                    "EasyOCR is selected but VISION_EASYOCR_ENABLED is false.",
                )
            return self._easyocr.recognize(image, psm)
        try:
            blocks = self.tesseract.recognize(image, psm)
        except VisionError:
            if not self.easyocr_enabled:
                raise
            return self._easyocr.recognize(image, psm)
        if self.easyocr_enabled and blocks:
            mean = sum(block.confidence for block in blocks) / len(blocks)
            if mean < self.fallback_threshold:
                return self._easyocr.recognize(image, psm)
        return blocks
