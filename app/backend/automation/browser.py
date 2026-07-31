from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .contracts import ActionTarget, ActionType, AutomationAction, AutomationError, AutomationErrorCode


class BrowserAgent:
    def __init__(
        self,
        profile_directory: Path,
        download_directory: Path,
        *,
        headless: bool = False,
        navigation_timeout_ms: int = 30_000,
    ) -> None:
        self.profile_directory = profile_directory
        self.download_directory = download_directory
        self.headless = headless
        self.navigation_timeout_ms = navigation_timeout_ms
        self._playwright: Any = None
        self._context: Any = None
        self._active_page_index = 0
        self.cancel_event = asyncio.Event()

    @staticmethod
    def package_available() -> bool:
        return importlib.util.find_spec("playwright") is not None

    async def start(self) -> None:
        if self._context is not None:
            return
        try:
            from playwright.async_api import async_playwright

            self.profile_directory.mkdir(parents=True, exist_ok=True)
            self.download_directory.mkdir(parents=True, exist_ok=True)
            self._playwright = await async_playwright().start()
            self._context = await self._playwright.chromium.launch_persistent_context(
                str(self.profile_directory),
                headless=self.headless,
                accept_downloads=True,
                downloads_path=str(self.download_directory),
            )
            self._context.set_default_timeout(self.navigation_timeout_ms)
            self._context.set_default_navigation_timeout(self.navigation_timeout_ms)
            if not self._context.pages:
                await self._context.new_page()
        except Exception as exc:
            await self.close()
            raise AutomationError(AutomationErrorCode.BROWSER_NOT_READY, "Playwright Chromium is unavailable.") from exc

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

    def cancel(self) -> None:
        self.cancel_event.set()

    def reset(self) -> None:
        self.cancel_event.clear()

    async def execute(self, action: AutomationAction) -> tuple[dict[str, Any], dict[str, Any]]:
        await self.start()
        self._check_cancelled()
        pages = self._context.pages
        page = pages[min(self._active_page_index, len(pages) - 1)]
        kind = action.action_type
        output: dict[str, Any] = {}
        verification: dict[str, Any] = {}
        if kind in {ActionType.BROWSER_OPEN, ActionType.BROWSER_NAVIGATE}:
            url = self._safe_url(action.target)
            before = page.url
            await page.goto(url, wait_until="domcontentloaded", timeout=round(action.timeout_seconds * 1_000))
            self._check_cancelled()
            verification = {
                "url_changed": page.url != before,
                "url": page.url,
                "matched": self._url_matches(page.url, action),
            }
            output = {"url": page.url, "title": await page.title()}
        elif kind is ActionType.BROWSER_NEW_TAB:
            before = len(pages)
            page = await self._context.new_page()
            self._active_page_index = len(self._context.pages) - 1
            if action.target and action.target.url:
                await page.goto(action.target.url, wait_until="domcontentloaded")
            output = {"tab_index": self._active_page_index, "url": page.url}
            verification = {"tab_count_changed": len(self._context.pages) == before + 1}
        elif kind is ActionType.BROWSER_SWITCH_TAB:
            index = int(action.parameters.get("index", 0))
            if not 0 <= index < len(pages):
                raise AutomationError(AutomationErrorCode.TARGET_NOT_FOUND, "Browser tab index was not found.")
            self._active_page_index = index
            page = pages[index]
            await page.bring_to_front()
            output = {"tab_index": index, "url": page.url}
            verification = {"active_tab": index}
        elif kind is ActionType.BROWSER_CLOSE_TAB:
            before = len(pages)
            if before <= 1:
                raise AutomationError(
                    AutomationErrorCode.ACTION_NOT_ALLOWED, "The final automation tab cannot be closed."
                )
            await page.close()
            self._active_page_index = max(0, self._active_page_index - 1)
            output = {"tab_count": len(self._context.pages)}
            verification = {"tab_count_changed": len(self._context.pages) == before - 1}
        elif kind in {
            ActionType.BROWSER_CLICK,
            ActionType.BROWSER_FILL,
            ActionType.BROWSER_SELECT,
            ActionType.BROWSER_PRESS,
        }:
            locator = self._locator(page, action.target)
            if await locator.count() != 1:
                raise AutomationError(AutomationErrorCode.TARGET_AMBIGUOUS, "Browser target was missing or ambiguous.")
            if kind is ActionType.BROWSER_CLICK:
                before_url = page.url
                before_frame = await page.screenshot()
                await locator.click()
                after_frame = await page.screenshot()
                verification = {
                    "state_changed": page.url != before_url or before_frame != after_frame,
                }
                if "text_appeared" in action.expected_result:
                    expected = str(action.expected_result["text_appeared"])
                    verification["text_appeared"] = await page.get_by_text(expected, exact=True).count() > 0
            elif kind is ActionType.BROWSER_FILL:
                value = str(action.parameters.get("value", ""))
                await locator.fill(value)
                verification = {"value_changed": await locator.input_value() == value}
                output = {"characters": len(value)}
            elif kind is ActionType.BROWSER_SELECT:
                value = str(action.parameters.get("value", ""))
                selected = await locator.select_option(value)
                verification = {"selected": value in selected}
            else:
                key = str(action.parameters.get("key", "Enter"))
                await locator.press(key)
                verification = {"key_pressed": key}
        elif kind is ActionType.BROWSER_SCROLL:
            delta = int(action.parameters.get("delta_y", 600))
            before = await page.evaluate("window.scrollY")
            await page.mouse.wheel(0, delta)
            after = await page.evaluate("window.scrollY")
            output = {"scroll_y": after}
            verification = {"scroll_changed": before != after or delta == 0}
        elif kind is ActionType.BROWSER_EXTRACT:
            locator = self._locator(page, action.target) if action.target else page.locator("main")
            text = await locator.inner_text(timeout=round(action.timeout_seconds * 1_000))
            output = {"text": text[:50_000]}
            verification = {"text_extracted": bool(text.strip())}
        elif kind is ActionType.BROWSER_WAIT:
            locator = self._locator(page, action.target)
            await locator.wait_for(state="visible", timeout=round(action.timeout_seconds * 1_000))
            verification = {"visible": await locator.is_visible()}
        elif kind is ActionType.BROWSER_DOWNLOAD:
            locator = self._locator(page, action.target)
            async with page.expect_download(timeout=round(action.timeout_seconds * 1_000)) as download_info:
                await locator.click()
            download = await download_info.value
            destination = self.download_directory / download.suggested_filename
            if destination.exists():
                raise AutomationError(AutomationErrorCode.FILE_CONFLICT, "Download destination already exists.")
            await download.save_as(destination)
            output = {"path": str(destination), "filename": destination.name}
            verification = {"download_completed": destination.is_file() and destination.stat().st_size >= 0}
        elif kind is ActionType.VERIFY:
            verification = await self._verify(page, action)
        else:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Unsupported browser action.")
        if verification and not all(
            value for key, value in verification.items() if key not in {"url", "active_tab", "key_pressed"}
        ):
            raise AutomationError(AutomationErrorCode.VERIFICATION_FAILED, "Browser post-action verification failed.")
        return output, verification

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise AutomationError(AutomationErrorCode.ACTION_CANCELLED, "Browser automation cancelled.")

    @staticmethod
    def _safe_url(target: ActionTarget | None) -> str:
        url = target.url if target else None
        parsed = urlparse(url or "")
        if parsed.scheme not in {"http", "https", "file"}:
            raise AutomationError(
                AutomationErrorCode.ACTION_NOT_ALLOWED, "Only HTTP(S) and local file URLs are allowed."
            )
        return str(url)

    @staticmethod
    def _locator(page: Any, target: ActionTarget | None) -> Any:
        if target is None:
            raise AutomationError(AutomationErrorCode.TARGET_NOT_FOUND, "Browser target is required.")
        if target.selector:
            return page.locator(target.selector)
        if target.role and target.name:
            return page.get_by_role(target.role, name=target.name, exact=True)
        if target.label:
            return page.get_by_label(target.label, exact=True)
        if target.text:
            return page.get_by_text(target.text, exact=True)
        raise AutomationError(AutomationErrorCode.TARGET_NOT_FOUND, "No reliable browser locator was provided.")

    @staticmethod
    def _url_matches(url: str, action: AutomationAction) -> bool:
        expected = action.expected_result.get("url_contains")
        return str(expected) in url if expected else bool(url)

    async def _verify(self, page: Any, action: AutomationAction) -> dict[str, Any]:
        expected = action.expected_result
        checks: dict[str, Any] = {}
        if "url_contains" in expected:
            checks["url_matches"] = str(expected["url_contains"]) in page.url
        if action.target and any((action.target.selector, action.target.role, action.target.label, action.target.text)):
            locator = self._locator(page, action.target)
            checks["visible"] = await locator.count() == 1 and await locator.is_visible()
        return checks or {"page_available": not page.is_closed()}
