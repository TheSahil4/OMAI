from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.backend.core.config import settings
from app.backend.vision.bootstrap import get_vision_pipeline

from .browser import BrowserAgent
from .desktop import DesktopAgent, TargetRevalidator
from .executor import AutomationExecutor
from .filesystem import SafeFilesystem
from .monitor import WatchdogManager
from .permissions import ConfirmationStore, PermissionPolicy
from .planner import AutomationPlanner
from .service import AutomationService
from .windows import WindowsController


@lru_cache(maxsize=1)
def get_automation_service() -> AutomationService:
    roots = settings.parsed_automation_allowed_roots
    filesystem = SafeFilesystem(roots)
    watchers = WatchdogManager(filesystem)
    policy = PermissionPolicy()
    confirmations = ConfirmationStore(settings.automation_confirmation_ttl_seconds)
    planner = AutomationPlanner(
        policy,
        roots[0],
        settings.automation_require_confirmation,
        settings.automation_max_retries,
    )
    browser = BrowserAgent(
        Path(settings.automation_browser_profile),
        Path(settings.automation_download_directory),
        headless=settings.automation_browser_headless,
        navigation_timeout_ms=round(settings.automation_action_timeout_seconds * 1_000),
    )
    revalidator = TargetRevalidator(
        get_vision_pipeline(),
        settings.automation_target_max_age_ms,
        settings.automation_target_confidence_threshold,
    )
    desktop = DesktopAgent(
        revalidator,
        movement_duration=settings.automation_mouse_move_duration_seconds,
        screenshot_before=settings.automation_screenshot_before_action,
        screenshot_after=settings.automation_screenshot_after_action,
    )
    executor = AutomationExecutor(
        planner,
        confirmations,
        browser,
        desktop,
        filesystem,
        watchers,
        WindowsController(),
        enabled=settings.automation_enabled,
    )
    return AutomationService(planner, executor, confirmations)
