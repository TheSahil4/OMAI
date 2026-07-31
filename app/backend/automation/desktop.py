from __future__ import annotations

from datetime import UTC, datetime
from threading import Event
from typing import Any

from app.backend.vision.contracts import TargetDescriptor
from app.backend.vision.pipeline import VisionPipeline

from .contracts import AutomationError, AutomationErrorCode


class TargetRevalidator:
    def __init__(
        self,
        vision: VisionPipeline,
        max_age_ms: int = 1_500,
        confidence_threshold: float = 0.65,
    ) -> None:
        self.vision = vision
        self.max_age_ms = max_age_ms
        self.confidence_threshold = confidence_threshold

    def validate(self, target: TargetDescriptor) -> tuple[int, int, str | None]:
        if not target.visible or target.confidence < self.confidence_threshold:
            raise AutomationError(AutomationErrorCode.TARGET_NOT_FOUND, "Target is not visible or confident enough.")
        monitor_id = target.monitor_id or 1
        monitors = self.vision.capture_service.monitors()
        monitor = next((item for item in monitors if item.monitor_id == monitor_id), None)
        if monitor is None:
            raise AutomationError(AutomationErrorCode.TARGET_OUT_OF_BOUNDS, "Target monitor is unavailable.")
        age_ms = (datetime.now(UTC) - target.captured_at).total_seconds() * 1_000
        selected = target
        frame_id: str | None = target.frame_id
        if age_ms > self.max_age_ms:
            image, selected_monitor = self.vision.capture(monitor_id)
            frame = self.vision.analyze_image(image, monitor_id=selected_monitor, include_preview=False)
            candidates = [
                item
                for item in frame.elements
                if item.visible
                and item.confidence >= self.confidence_threshold
                and item.target_type == target.target_type
                and self._same_label(item, target)
                and abs(item.center_x - target.center_x) <= frame.image_width * 0.15
                and abs(item.center_y - target.center_y) <= frame.image_height * 0.15
            ]
            if not candidates:
                raise AutomationError(AutomationErrorCode.TARGET_NOT_FOUND, "Fresh target match was not found.")
            if len(candidates) != 1:
                raise AutomationError(AutomationErrorCode.TARGET_AMBIGUOUS, "Fresh target match is ambiguous.")
            selected = candidates[0]
            frame_id = frame.frame_id
        x = round(monitor.x + selected.center_x / monitor.dpi_scale)
        y = round(monitor.y + selected.center_y / monitor.dpi_scale)
        if not (monitor.x <= x < monitor.x + monitor.width and monitor.y <= y < monitor.y + monitor.height):
            raise AutomationError(
                AutomationErrorCode.TARGET_OUT_OF_BOUNDS, "Target coordinates are outside display bounds."
            )
        return x, y, frame_id

    @staticmethod
    def _same_label(current: TargetDescriptor, previous: TargetDescriptor) -> bool:
        expected = (previous.label or previous.text or "").strip().casefold()
        actual = (current.label or current.text or "").strip().casefold()
        return not expected or expected == actual


class DesktopAgent:
    def __init__(
        self,
        revalidator: TargetRevalidator,
        module: Any | None = None,
        movement_duration: float = 0.2,
        screenshot_before: bool = True,
        screenshot_after: bool = True,
    ) -> None:
        self.revalidator = revalidator
        self._module = module
        self.movement_duration = movement_duration
        self.screenshot_before = screenshot_before
        self.screenshot_after = screenshot_after
        self.cancel_event = Event()

    def _gui(self) -> Any:
        if self._module is None:
            import pyautogui  # type: ignore[import-untyped]

            self._module = pyautogui
        self._module.FAILSAFE = True
        return self._module

    def reset(self) -> None:
        self.cancel_event.clear()

    def emergency_stop(self) -> None:
        self.cancel_event.set()

    def _check(self) -> None:
        if self.cancel_event.is_set():
            raise AutomationError(AutomationErrorCode.EMERGENCY_STOP, "Desktop automation was stopped.")

    def move(self, x: int, y: int) -> dict[str, object]:
        self._check()
        self._gui().moveTo(x, y, duration=self.movement_duration)
        return {"x": x, "y": y}

    def click_target(self, target: TargetDescriptor, kind: str = "click") -> dict[str, object]:
        self._check()
        x, y, frame_id = self.revalidator.validate(target)
        gui = self._gui()
        gui.moveTo(x, y, duration=self.movement_duration)
        self._check()
        if kind == "double":
            gui.doubleClick()
        elif kind == "right":
            gui.rightClick()
        else:
            gui.click()
        return {"x": x, "y": y, "frame_id": frame_id}

    def type_text(self, text: str, interval: float = 0.02) -> dict[str, object]:
        self._check()
        for start in range(0, len(text), 32):
            self._check()
            self._gui().write(text[start : start + 32], interval=interval)
        return {"characters": len(text)}

    def hotkey(self, keys: list[str]) -> dict[str, object]:
        self._check()
        self._gui().hotkey(*keys)
        return {"keys": keys}

    def scroll(self, amount: int) -> dict[str, object]:
        self._check()
        self._gui().scroll(amount)
        return {"amount": amount}

    def screenshot_frame(self, monitor_id: int = 1) -> str:
        self._check()
        image, selected = self.revalidator.vision.capture(monitor_id)
        return self.revalidator.vision.analyze_image(
            image,
            monitor_id=selected,
            include_ocr=False,
            include_preview=False,
        ).frame_id
