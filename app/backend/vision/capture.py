"""Explicit, DPI-aware screen capture using MSS."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import cv2
import mss
import numpy as np

from app.backend.vision.contracts import (
    BoundingBox,
    CaptureRegion,
    MonitorDescriptor,
    VisionError,
    VisionErrorCode,
)


def enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        with suppress(AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


class ScreenCaptureService:
    def __init__(self, factory: Callable[..., Any] | None = None) -> None:
        self._factory = factory or mss.mss
        enable_windows_dpi_awareness()

    def monitors(self) -> list[MonitorDescriptor]:
        try:
            with self._factory() as screen:
                raw = list(screen.monitors)[1:]
        except (OSError, mss.exception.ScreenShotError) as exc:
            raise VisionError(VisionErrorCode.CAPTURE_FAILED, "Screen capture is unavailable") from exc
        return [
            MonitorDescriptor(
                monitor_id=index,
                name=f"Display {index}",
                x=int(item["left"]),
                y=int(item["top"]),
                width=int(item["width"]),
                height=int(item["height"]),
                is_primary=index == 1,
            )
            for index, item in enumerate(raw, start=1)
        ]

    def capture(
        self,
        monitor_id: int = 1,
        region: CaptureRegion | None = None,
        *,
        with_cursor: bool = False,
        exclude_regions: list[CaptureRegion] | None = None,
    ) -> tuple[np.ndarray, MonitorDescriptor]:
        monitors = self.monitors()
        monitor = next((item for item in monitors if item.monitor_id == monitor_id), None)
        if monitor is None:
            raise VisionError(VisionErrorCode.MONITOR_NOT_FOUND, f"Monitor {monitor_id} was not found")
        bounds = BoundingBox(x=monitor.x, y=monitor.y, width=monitor.width, height=monitor.height)
        selected = region or CaptureRegion(**bounds.model_dump())
        if not _contains(bounds, selected):
            raise VisionError(
                VisionErrorCode.INVALID_REGION,
                "Capture region must be fully contained by the selected monitor",
            )
        spec = {
            "left": selected.x,
            "top": selected.y,
            "width": selected.width,
            "height": selected.height,
        }
        try:
            try:
                context = self._factory(with_cursor=with_cursor)
            except TypeError:
                context = self._factory()
            with context as screen:
                shot = screen.grab(spec)
                image = np.asarray(shot, dtype=np.uint8)
        except (OSError, mss.exception.ScreenShotError) as exc:
            raise VisionError(VisionErrorCode.CAPTURE_FAILED, "Screen capture failed") from exc
        if image.ndim != 3 or image.shape[2] < 3:
            raise VisionError(VisionErrorCode.CAPTURE_FAILED, "Screen capture returned invalid pixels")
        bgr = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR) if image.shape[2] == 4 else image[:, :, :3].copy()
        for exclusion in exclude_regions or []:
            overlap = _intersection(selected, exclusion)
            if overlap is None:
                continue
            x1, y1 = overlap.x - selected.x, overlap.y - selected.y
            cv2.rectangle(bgr, (x1, y1), (x1 + overlap.width, y1 + overlap.height), (0, 0, 0), -1)
        return bgr, monitor


def _contains(container: BoundingBox, child: BoundingBox) -> bool:
    return (
        child.x >= container.x
        and child.y >= container.y
        and child.right <= container.right
        and child.bottom <= container.bottom
    )


def _intersection(first: BoundingBox, second: BoundingBox) -> BoundingBox | None:
    left, top = max(first.x, second.x), max(first.y, second.y)
    right, bottom = min(first.right, second.right), min(first.bottom, second.bottom)
    if right <= left or bottom <= top:
        return None
    return BoundingBox(x=left, y=top, width=right - left, height=bottom - top)
