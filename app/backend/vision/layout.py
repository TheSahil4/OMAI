from __future__ import annotations

from datetime import datetime

import cv2
import numpy as np

from .contracts import (
    BoundingBox,
    OCRTextBlock,
    TargetDescriptor,
    VisualRelationship,
)


def _overlap(first: BoundingBox, second: BoundingBox) -> float:
    width = max(0, min(first.right, second.right) - max(first.x, second.x))
    height = max(0, min(first.bottom, second.bottom) - max(first.y, second.y))
    return (width * height) / max(1, min(first.area, second.area))


def _contains(outer: BoundingBox, inner: BoundingBox) -> bool:
    return (
        outer.x <= inner.x
        and outer.y <= inner.y
        and outer.right >= inner.right
        and outer.bottom >= inner.bottom
    )


class LayoutAnalyzer:
    def analyze(
        self,
        image: np.ndarray,
        text_blocks: list[OCRTextBlock],
        *,
        frame_id: str,
        captured_at: datetime,
        monitor_id: int | None,
    ) -> tuple[list[TargetDescriptor], list[VisualRelationship]]:
        height, width = image.shape[:2]
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        edges = cv2.Canny(gray, 55, 160)
        contours, _ = cv2.findContours(edges, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        candidates: list[tuple[BoundingBox, str, float]] = []
        image_area = width * height
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < 80:
                continue
            x, y, box_width, box_height = cv2.boundingRect(contour)
            if box_width < 5 or box_height < 5 or box_width * box_height > image_area * 0.98:
                continue
            box = BoundingBox(x=x, y=y, width=box_width, height=box_height)
            shape = self._classify(box, area, width, height, contour)
            rectangularity = min(1.0, area / max(1, box.area))
            candidates.append((box, shape, 0.45 + rectangularity * 0.45))

        lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 60, minLineLength=35, maxLineGap=8)
        if lines is not None:
            for raw in lines[:100]:
                x1, y1, x2, y2 = (int(value) for value in raw[0])
                box = BoundingBox(
                    x=min(x1, x2),
                    y=min(y1, y2),
                    width=max(1, abs(x2 - x1)),
                    height=max(1, abs(y2 - y1)),
                )
                candidates.append((box, "line", 0.65))

        candidates = self._deduplicate(candidates)
        elements: list[TargetDescriptor] = []
        for index, (box, kind, confidence) in enumerate(candidates, start=1):
            contained = [block for block in text_blocks if _overlap(box, block.bounding_box) >= 0.5]
            label = " ".join(block.text for block in contained).strip() or None
            elements.append(
                TargetDescriptor(
                    target_id=f"{frame_id}-target-{index}",
                    target_type=kind,
                    label=label,
                    text=label,
                    bounding_box=box,
                    center_x=box.x + box.width // 2,
                    center_y=box.y + box.height // 2,
                    monitor_id=monitor_id,
                    confidence=min(1.0, confidence + (0.08 if label else 0)),
                    z_order=index - 1,
                    enabled_guess=None if kind in {"panel", "card", "image", "line"} else True,
                    frame_id=frame_id,
                    captured_at=captured_at,
                )
            )
        for block in text_blocks:
            box = block.bounding_box
            elements.append(
                TargetDescriptor(
                    target_id=f"{frame_id}-text-{block.block_id}",
                    target_type="text",
                    label=block.text,
                    text=block.text,
                    bounding_box=box,
                    center_x=box.x + box.width // 2,
                    center_y=box.y + box.height // 2,
                    monitor_id=monitor_id,
                    confidence=block.confidence,
                    z_order=len(elements),
                    enabled_guess=False,
                    source="ocr",
                    frame_id=frame_id,
                    captured_at=captured_at,
                )
            )
        elements = self._assign_hierarchy(elements)
        relationships = self._relationships(elements, text_blocks)
        return elements, relationships

    @staticmethod
    def _classify(
        box: BoundingBox,
        contour_area: float,
        image_width: int,
        image_height: int,
        contour: np.ndarray,
    ) -> str:
        ratio = box.width / max(1, box.height)
        coverage = box.area / (image_width * image_height)
        vertices = len(cv2.approxPolyDP(contour, 0.03 * cv2.arcLength(contour, True), True))
        if coverage > 0.45:
            return "large_container"
        if box.x < image_width * 0.2 and box.height > image_height * 0.45:
            return "navigation"
        if coverage > 0.15 and 0.5 < ratio < 2.5:
            return "modal"
        if coverage > 0.06:
            return "panel"
        if box.height <= 44 and ratio >= 3:
            return "input"
        if 1.5 <= ratio <= 6 and box.height <= 90:
            return "button"
        if box.width <= 48 and box.height <= 48:
            return "icon"
        if vertices == 3:
            return "arrow"
        if 0.7 <= ratio <= 1.5 and contour_area / box.area > 0.65:
            return "flowchart_block"
        if coverage > 0.015:
            return "card"
        return "image"

    @staticmethod
    def _deduplicate(
        candidates: list[tuple[BoundingBox, str, float]],
    ) -> list[tuple[BoundingBox, str, float]]:
        output: list[tuple[BoundingBox, str, float]] = []
        for candidate in sorted(candidates, key=lambda item: item[0].area, reverse=True):
            if any(
                candidate[1] == present[1]
                and _overlap(candidate[0], present[0]) > 0.92
                for present in output
            ):
                continue
            output.append(candidate)
        return output[:300]

    @staticmethod
    def _assign_hierarchy(elements: list[TargetDescriptor]) -> list[TargetDescriptor]:
        parents: dict[str, str] = {}
        children: dict[str, list[str]] = {}
        for child in elements:
            enclosing = [
                parent
                for parent in elements
                if parent.target_id != child.target_id
                and parent.bounding_box.area > child.bounding_box.area
                and _contains(parent.bounding_box, child.bounding_box)
            ]
            if enclosing:
                parent = min(enclosing, key=lambda item: item.bounding_box.area)
                parents[child.target_id] = parent.target_id
                children.setdefault(parent.target_id, []).append(child.target_id)
        return [
            item.model_copy(
                update={
                    "parent_id": parents.get(item.target_id),
                    "children": children.get(item.target_id, []),
                }
            )
            for item in elements
        ]

    @staticmethod
    def _relationships(
        elements: list[TargetDescriptor],
        blocks: list[OCRTextBlock],
    ) -> list[VisualRelationship]:
        relationships: list[VisualRelationship] = []
        for element in elements:
            if element.parent_id:
                relationships.append(
                    VisualRelationship(
                        source_id=element.parent_id,
                        target_id=element.target_id,
                        relationship="contains",
                        confidence=0.9,
                    )
                )
            for block in blocks:
                if _overlap(element.bounding_box, block.bounding_box) >= 0.5:
                    relationships.append(
                        VisualRelationship(
                            source_id=element.target_id,
                            target_id=block.block_id,
                            relationship="contains",
                            confidence=0.92,
                        )
                    )
            if element.target_type == "input" and not element.label:
                nearby = [
                    block
                    for block in blocks
                    if block.bounding_box.right <= element.bounding_box.x + 20
                    and abs(
                        (block.bounding_box.y + block.bounding_box.height // 2)
                        - element.center_y
                    )
                    < max(30, element.bounding_box.height)
                ]
                if nearby:
                    label = min(
                        nearby,
                        key=lambda block: element.bounding_box.x - block.bounding_box.right,
                    )
                    relationships.append(
                        VisualRelationship(
                            source_id=label.block_id,
                            target_id=element.target_id,
                            relationship="labels",
                            confidence=0.7,
                        )
                    )
        return relationships


def deterministic_summary(
    width: int,
    height: int,
    elements: list[TargetDescriptor],
    text_blocks: list[OCRTextBlock],
) -> str:
    counts: dict[str, int] = {}
    for element in elements:
        counts[element.target_type] = counts.get(element.target_type, 0) + 1
    highlights = ", ".join(
        f"{count} {kind.replace('_', ' ')}{'s' if count != 1 else ''}"
        for kind, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:5]
    )
    base = f"A {width}x{height} visual frame with {len(text_blocks)} text blocks"
    return f"{base} and {highlights}." if highlights else f"{base}."
