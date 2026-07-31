from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.backend.vision.contracts import TargetDescriptor


def utcnow() -> datetime:
    return datetime.now(UTC)


class AutomationModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    BLOCKED = "BLOCKED"


class PlanStatus(StrEnum):
    PENDING = "PENDING"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class ActionStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ActionType(StrEnum):
    BROWSER_OPEN = "browser_open"
    BROWSER_NAVIGATE = "browser_navigate"
    BROWSER_NEW_TAB = "browser_new_tab"
    BROWSER_SWITCH_TAB = "browser_switch_tab"
    BROWSER_CLOSE_TAB = "browser_close_tab"
    BROWSER_CLICK = "browser_click"
    BROWSER_FILL = "browser_fill"
    BROWSER_SELECT = "browser_select"
    BROWSER_PRESS = "browser_press"
    BROWSER_SCROLL = "browser_scroll"
    BROWSER_EXTRACT = "browser_extract"
    BROWSER_DOWNLOAD = "browser_download"
    BROWSER_WAIT = "browser_wait"
    DESKTOP_MOVE = "desktop_move"
    DESKTOP_CLICK = "desktop_click"
    DESKTOP_DOUBLE_CLICK = "desktop_double_click"
    DESKTOP_RIGHT_CLICK = "desktop_right_click"
    DESKTOP_TYPE = "desktop_type"
    DESKTOP_HOTKEY = "desktop_hotkey"
    DESKTOP_SCROLL = "desktop_scroll"
    DESKTOP_OPEN_APP = "desktop_open_app"
    DESKTOP_FOCUS_WINDOW = "desktop_focus_window"
    DESKTOP_CLOSE_WINDOW = "desktop_close_window"
    FILESYSTEM_LIST = "filesystem_list"
    FILESYSTEM_CREATE_FOLDER = "filesystem_create_folder"
    FILESYSTEM_MOVE = "filesystem_move"
    FILESYSTEM_COPY = "filesystem_copy"
    FILESYSTEM_RENAME = "filesystem_rename"
    FILESYSTEM_DELETE = "filesystem_delete"
    FILESYSTEM_WATCH = "filesystem_watch"
    WAIT = "wait"
    VERIFY = "verify"


class AutomationErrorCode(StrEnum):
    AUTOMATION_DISABLED = "AUTOMATION_DISABLED"
    ACTION_NOT_ALLOWED = "ACTION_NOT_ALLOWED"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
    PLAN_EXPIRED = "PLAN_EXPIRED"
    TARGET_STALE = "TARGET_STALE"
    TARGET_NOT_FOUND = "TARGET_NOT_FOUND"
    TARGET_AMBIGUOUS = "TARGET_AMBIGUOUS"
    TARGET_OUT_OF_BOUNDS = "TARGET_OUT_OF_BOUNDS"
    BROWSER_NOT_READY = "BROWSER_NOT_READY"
    NAVIGATION_TIMEOUT = "NAVIGATION_TIMEOUT"
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    DESKTOP_ACCESS_FAILED = "DESKTOP_ACCESS_FAILED"
    WINDOW_NOT_FOUND = "WINDOW_NOT_FOUND"
    PATH_NOT_ALLOWED = "PATH_NOT_ALLOWED"
    FILE_CONFLICT = "FILE_CONFLICT"
    ACTION_CANCELLED = "ACTION_CANCELLED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    EMERGENCY_STOP = "EMERGENCY_STOP"


class AutomationError(RuntimeError):
    def __init__(self, code: AutomationErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class RetryPolicy(AutomationModel):
    max_attempts: int = Field(default=1, ge=1, le=3)
    delay_seconds: float = Field(default=0.25, ge=0, le=5)


class ActionTarget(AutomationModel):
    selector: str | None = Field(default=None, max_length=500)
    role: str | None = Field(default=None, max_length=80)
    name: str | None = Field(default=None, max_length=300)
    label: str | None = Field(default=None, max_length=300)
    text: str | None = Field(default=None, max_length=1_000)
    url: str | None = Field(default=None, max_length=4_096)
    path: str | None = Field(default=None, max_length=4_096)
    window_title: str | None = Field(default=None, max_length=500)
    vision_target: TargetDescriptor | None = None


class AutomationAction(AutomationModel):
    action_id: str = Field(default_factory=lambda: str(uuid4()))
    action_type: ActionType
    parameters: dict[str, Any] = Field(default_factory=dict)
    target: ActionTarget | None = None
    expected_result: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=30, gt=0, le=120)
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_confirmation: bool = False
    status: ActionStatus = ActionStatus.PENDING
    error: str | None = None


class ActionPlan(AutomationModel):
    plan_id: str = Field(default_factory=lambda: str(uuid4()))
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    source: str = Field(default="frontend", max_length=50)
    goal: str = Field(min_length=1, max_length=4_000)
    actions: list[AutomationAction] = Field(min_length=1, max_length=50)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_confirmation: bool = False
    status: PlanStatus = PlanStatus.PENDING
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime = Field(default_factory=lambda: utcnow() + timedelta(minutes=5))

    @model_validator(mode="after")
    def validate_expiry(self) -> ActionPlan:
        if self.expires_at <= self.created_at:
            raise ValueError("Plan expiry must follow creation")
        return self


class PlanRequest(AutomationModel):
    goal: str = Field(min_length=1, max_length=4_000)
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    source: str = Field(default="frontend", max_length=50)
    actions: list[AutomationAction] | None = Field(default=None, max_length=50)


class ExecuteRequest(AutomationModel):
    plan_id: str
    confirmations: dict[str, str] = Field(default_factory=dict)


class ConfirmationRequest(AutomationModel):
    plan_id: str
    action_id: str


class ConfirmationGrant(AutomationModel):
    plan_id: str
    action_id: str
    token: str
    expires_at: datetime


class ActionResult(AutomationModel):
    action_id: str
    success: bool
    started_at: datetime
    finished_at: datetime
    duration_ms: float = Field(ge=0)
    attempts: int = Field(ge=0)
    output: dict[str, Any] = Field(default_factory=dict)
    verification: dict[str, Any] = Field(default_factory=dict)
    error_code: AutomationErrorCode | None = None
    error_message: str | None = None
    screenshot_frame_id: str | None = None


class ExecutionRecord(AutomationModel):
    execution_id: str = Field(default_factory=lambda: str(uuid4()))
    plan_id: str
    status: PlanStatus
    current_action_id: str | None = None
    results: list[ActionResult] = Field(default_factory=list)
    summary: str = ""
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None


class WatchRequest(AutomationModel):
    path: str
    recursive: bool = False


class AutomationHealth(AutomationModel):
    status: str
    enabled: bool
    playwright: str
    chromium: str
    browser_engine: str
    pyautogui: str
    display_access: str
    vision: str
    window_control: str
    filesystem: str
    watchdog: str
    emergency_stop: str
