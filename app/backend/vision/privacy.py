from __future__ import annotations

import re

import cv2
import numpy as np

from .contracts import OCRTextBlock

_PATTERNS = (
    re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
    re.compile(r"\b\d{4,8}\b"),
    re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", re.IGNORECASE),
    re.compile(r"(?:\+?\d[\d ()-]{7,}\d)"),
    re.compile(r"\b(?:sk|api|key|token)[_-]?[A-Za-z0-9_-]{12,}\b", re.IGNORECASE),
    re.compile(r"\b(?:password|passwd|otp|secret)\s*[:=]\s*\S+", re.IGNORECASE),
)


def is_sensitive_text(text: str) -> bool:
    return any(pattern.search(text) for pattern in _PATTERNS)


def redact_text_blocks(
    image: np.ndarray,
    blocks: list[OCRTextBlock],
) -> tuple[np.ndarray, list[OCRTextBlock], int]:
    redacted_image = image.copy()
    output: list[OCRTextBlock] = []
    count = 0
    for block in blocks:
        if is_sensitive_text(block.text):
            box = block.bounding_box
            cv2.rectangle(
                redacted_image,
                (box.x, box.y),
                (box.right, box.bottom),
                (0, 0, 0),
                thickness=-1,
            )
            output.append(block.model_copy(update={"text": "[REDACTED]", "redacted": True}))
            count += 1
        else:
            output.append(block)
    return redacted_image, output, count
