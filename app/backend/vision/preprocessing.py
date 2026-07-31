"""Configurable OpenCV decoding and preprocessing."""

from __future__ import annotations

from typing import cast

import cv2
import numpy as np

from app.backend.vision.contracts import PreprocessingOptions, VisionError, VisionErrorCode


def decode_image(data: bytes, *, max_width: int, max_height: int, max_bytes: int) -> np.ndarray:
    if not data:
        raise VisionError(VisionErrorCode.IMAGE_DECODE_FAILED, "Image is empty")
    if len(data) > max_bytes:
        raise VisionError(VisionErrorCode.IMAGE_TOO_LARGE, "Image exceeds the configured upload limit")
    encoded = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise VisionError(VisionErrorCode.IMAGE_DECODE_FAILED, "Image could not be decoded")
    height, width = image.shape[:2]
    if width > max_width or height > max_height:
        raise VisionError(
            VisionErrorCode.IMAGE_TOO_LARGE,
            f"Image dimensions exceed {max_width}x{max_height}",
        )
    return image


def preprocess(image: np.ndarray, options: PreprocessingOptions) -> np.ndarray:
    result = image.copy()
    if options.resize_scale != 1.0:
        interpolation = cv2.INTER_CUBIC if options.resize_scale > 1 else cv2.INTER_AREA
        result = cv2.resize(result, None, fx=options.resize_scale, fy=options.resize_scale, interpolation=interpolation)
    if options.grayscale and result.ndim == 3:
        result = cv2.cvtColor(result, cv2.COLOR_BGR2GRAY)
    if options.contrast_enhancement:
        gray = _gray(result)
        result = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    if options.denoise:
        result = cv2.medianBlur(result, 3)
    if options.sharpen:
        sharpen_kernel = np.array(
            [[0, -1, 0], [-1, 5, -1], [0, -1, 0]],
            dtype=np.float32,
        )
        result = cv2.filter2D(result, -1, sharpen_kernel)
    if options.deskew:
        result = deskew(result)
    if options.threshold == "adaptive":
        result = cv2.adaptiveThreshold(
            _gray(result), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
        )
    elif options.threshold == "otsu":
        _, result = cv2.threshold(_gray(result), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if options.morphology != "none":
        morphology_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        operation = {
            "open": cv2.MORPH_OPEN,
            "close": cv2.MORPH_CLOSE,
            "dilate": cv2.MORPH_DILATE,
            "erode": cv2.MORPH_ERODE,
        }[options.morphology]
        result = cv2.morphologyEx(result, operation, morphology_kernel)
    if options.edge_detection:
        result = cv2.Canny(_gray(result), 60, 160)
    return result


def deskew(image: np.ndarray) -> np.ndarray:
    gray = _gray(image)
    coordinates = np.column_stack(np.where(cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1] > 0))
    if coordinates.shape[0] < 20:
        return image.copy()
    angle = cv2.minAreaRect(coordinates[:, ::-1].astype(np.float32))[-1]
    angle = -(90 + angle) if angle < -45 else -angle
    if abs(angle) < 0.1 or abs(angle) > 20:
        return image.copy()
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    border = 255 if image.ndim == 2 else (255, 255, 255)
    return cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border,
    )


def contour_boxes(image: np.ndarray, *, minimum_area: int = 25) -> list[tuple[int, int, int, int]]:
    edges = cv2.Canny(_gray(image), 50, 150)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    return [
        cast(tuple[int, int, int, int], cv2.boundingRect(contour))
        for contour in contours
        if cv2.contourArea(contour) >= minimum_area
    ]


def _gray(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
