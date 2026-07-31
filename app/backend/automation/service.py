from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from app.backend.core.config import settings

from .contracts import (
    ActionPlan,
    AutomationError,
    AutomationErrorCode,
    AutomationHealth,
    ConfirmationGrant,
    ExecutionRecord,
    PlanRequest,
)
from .executor import AutomationExecutor
from .permissions import ConfirmationStore
from .planner import AutomationPlanner


class AutomationService:
    _AFFIRMATIVE = {"confirm", "yes confirm", "yes, confirm", "proceed with the planned action"}
    _CANCEL = {"cancel", "stop", "cancel everything", "never mind"}

    def __init__(
        self,
        planner: AutomationPlanner,
        executor: AutomationExecutor,
        confirmations: ConfirmationStore,
    ) -> None:
        self.planner = planner
        self.executor = executor
        self.confirmations = confirmations
        self._pending_voice: dict[str, ActionPlan] = {}

    def plan(self, request: PlanRequest) -> ActionPlan:
        if not settings.automation_enabled:
            raise AutomationError(AutomationErrorCode.AUTOMATION_DISABLED, "Automation is disabled.")
        return self.planner.create(request)

    def confirm(self, plan_id: str, action_id: str) -> ConfirmationGrant:
        plan = self.planner.get(plan_id)
        action = next((item for item in plan.actions if item.action_id == action_id), None)
        if action is None or not action.requires_confirmation:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Action does not require confirmation.")
        return self.confirmations.grant(plan.plan_id, action)

    async def execute(self, plan_id: str, tokens: dict[str, str]) -> ExecutionRecord:
        return await self.executor.execute(plan_id, tokens)

    async def handle_voice(self, session_id: str, text: str) -> str:
        normalized = " ".join(text.casefold().split()).strip(".!?")
        if normalized in {"pause", "pause automation", "pause task"}:
            return "Automation paused between actions." if await self.executor.pause() else "No automation is running."
        if normalized in {"resume", "resume automation", "continue task"}:
            return "Automation resumed." if await self.executor.resume() else "Automation was not paused."
        if normalized in self._CANCEL:
            self._pending_voice.pop(session_id, None)
            await self.executor.emergency_stop()
            return "Automation stopped and pending actions were cancelled."
        pending = self._pending_voice.get(session_id)
        if pending is not None:
            if normalized in {"explain plan", "repeat planned action", "repeat"}:
                return self._confirmation_prompt(pending)
            if normalized not in self._AFFIRMATIVE:
                return "Confirmation was not accepted. Say confirm for this exact action, or say cancel."
            tokens = {
                action.action_id: self.confirmations.grant(pending.plan_id, action).token
                for action in pending.actions
                if action.requires_confirmation
            }
            self._pending_voice.pop(session_id, None)
            result = await self.executor.execute(pending.plan_id, tokens)
            return result.summary
        plan = self.plan(PlanRequest(goal=text, source="voice", request_id=f"voice-{session_id}"))
        if plan.requires_confirmation:
            self._pending_voice[session_id] = plan
            return self._confirmation_prompt(plan)
        result = await self.executor.execute(plan.plan_id, {})
        return result.summary

    @staticmethod
    def _confirmation_prompt(plan: ActionPlan) -> str:
        action = next(item for item in plan.actions if item.requires_confirmation)
        target = action.target.path if action.target and action.target.path else None
        target = target or (action.target.url if action.target and action.target.url else None)
        target = target or (action.target.name if action.target and action.target.name else "the specified target")
        action_name = action.action_type.value.replace("_", " ")
        return f"You are about to {action_name} on {target}. Say confirm to continue, or cancel."

    def health(self) -> AutomationHealth:
        playwright_available = importlib.util.find_spec("playwright") is not None
        pyautogui_available = importlib.util.find_spec("pyautogui") is not None
        watchdog_available = importlib.util.find_spec("watchdog") is not None
        chromium = "NOT_INSTALLED"
        if playwright_available:
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as runtime:
                    executable = Path(runtime.chromium.executable_path)
                    chromium = "READY" if executable.is_file() else "NOT_INSTALLED"
            except Exception:
                chromium = "NOT_READY"
        try:
            monitors = self.executor.desktop.revalidator.vision.capture_service.monitors()
            display = "READY" if monitors else "UNAVAILABLE"
        except Exception:
            display = "UNAVAILABLE"
        try:
            self.executor.windows.enumerate()
            window_control = "READY"
        except Exception:
            window_control = "UNAVAILABLE"
        ready = settings.automation_enabled and playwright_available and chromium == "READY" and pyautogui_available
        return AutomationHealth(
            status="READY" if ready else "DEGRADED",
            enabled=settings.automation_enabled,
            playwright="READY" if playwright_available else "NOT_INSTALLED",
            chromium=chromium,
            browser_engine="READY" if chromium == "READY" else "NOT_READY",
            pyautogui="READY" if pyautogui_available else "NOT_INSTALLED",
            display_access=display,
            vision="READY" if self.executor.desktop.revalidator.vision.enabled else "DISABLED",
            window_control=window_control,
            filesystem="READY" if self.executor.filesystem.roots else "NOT_READY",
            watchdog="READY" if watchdog_available else "NOT_INSTALLED",
            emergency_stop="READY",
        )

    def capabilities(self) -> dict[str, Any]:
        return {
            "browser": ["navigate", "tabs", "click", "fill", "select", "extract", "download", "verify"],
            "desktop": ["move", "vision_target_click", "type", "hotkey", "scroll", "window_control"],
            "filesystem": ["list", "create_folder", "copy", "move", "rename", "recycle", "watch"],
            "safety": ["risk_policy", "bound_confirmation", "cancellation", "emergency_stop", "audit_log"],
            "allowed_roots": [str(root) for root in self.executor.filesystem.roots],
            "application_aliases": sorted(self.executor.windows.ALIASES),
        }

    async def shutdown(self) -> None:
        self._pending_voice.clear()
        await self.executor.shutdown()
