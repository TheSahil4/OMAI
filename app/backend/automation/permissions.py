from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .contracts import (
    ActionType,
    AutomationAction,
    AutomationError,
    AutomationErrorCode,
    ConfirmationGrant,
    RiskLevel,
)

_LOW = {
    ActionType.BROWSER_OPEN,
    ActionType.BROWSER_NAVIGATE,
    ActionType.BROWSER_NEW_TAB,
    ActionType.BROWSER_SWITCH_TAB,
    ActionType.BROWSER_CLOSE_TAB,
    ActionType.BROWSER_SCROLL,
    ActionType.BROWSER_EXTRACT,
    ActionType.BROWSER_WAIT,
    ActionType.DESKTOP_MOVE,
    ActionType.DESKTOP_OPEN_APP,
    ActionType.DESKTOP_FOCUS_WINDOW,
    ActionType.FILESYSTEM_LIST,
    ActionType.WAIT,
    ActionType.VERIFY,
}
_MEDIUM = {
    ActionType.BROWSER_FILL,
    ActionType.BROWSER_SELECT,
    ActionType.BROWSER_PRESS,
    ActionType.BROWSER_DOWNLOAD,
    ActionType.DESKTOP_CLICK,
    ActionType.DESKTOP_DOUBLE_CLICK,
    ActionType.DESKTOP_RIGHT_CLICK,
    ActionType.DESKTOP_TYPE,
    ActionType.DESKTOP_HOTKEY,
    ActionType.DESKTOP_SCROLL,
    ActionType.DESKTOP_CLOSE_WINDOW,
    ActionType.FILESYSTEM_CREATE_FOLDER,
    ActionType.FILESYSTEM_MOVE,
    ActionType.FILESYSTEM_COPY,
    ActionType.FILESYSTEM_RENAME,
    ActionType.FILESYSTEM_WATCH,
}
_HIGH = {ActionType.FILESYSTEM_DELETE}
_BLOCKED_TERMS = {
    "password",
    "passcode",
    "otp",
    "one-time password",
    "captcha",
    "uac",
    "antivirus",
    "security settings",
    "credential",
    "payment card",
    "cvv",
}
_HIGH_TERMS = {
    "submit",
    "send",
    "post",
    "purchase",
    "buy",
    "upload",
    "account setting",
    "install",
    "administrator",
    "personal information",
}


class PermissionPolicy:
    def classify(self, action: AutomationAction) -> RiskLevel:
        serialized = json.dumps(
            {"target": action.target.model_dump() if action.target else {}, "parameters": action.parameters},
            default=str,
        ).casefold()
        if any(term in serialized for term in _BLOCKED_TERMS):
            return RiskLevel.BLOCKED
        if action.action_type in _HIGH or any(term in serialized for term in _HIGH_TERMS):
            return RiskLevel.HIGH
        if action.action_type is ActionType.BROWSER_CLICK:
            return RiskLevel.MEDIUM if any(term in serialized for term in _HIGH_TERMS) else RiskLevel.LOW
        if action.action_type in _MEDIUM:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW if action.action_type in _LOW else RiskLevel.HIGH

    def validate(self, action: AutomationAction, require_medium: bool = True) -> AutomationAction:
        risk = self.classify(action)
        if risk is RiskLevel.BLOCKED:
            raise AutomationError(
                AutomationErrorCode.ACTION_NOT_ALLOWED,
                "This action is blocked by the local automation safety policy.",
            )
        requires = risk is RiskLevel.HIGH or (risk is RiskLevel.MEDIUM and require_medium)
        return action.model_copy(update={"risk_level": risk, "requires_confirmation": requires})


@dataclass(slots=True)
class _StoredGrant:
    token_hash: str
    binding: str
    expires_at: datetime
    consumed: bool = False


class ConfirmationStore:
    def __init__(self, lifetime_seconds: int = 60) -> None:
        self.lifetime_seconds = lifetime_seconds
        self._grants: dict[tuple[str, str], _StoredGrant] = {}

    @staticmethod
    def _binding(action: AutomationAction) -> str:
        payload = action.model_dump(mode="json", exclude={"status", "error"})
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def grant(self, plan_id: str, action: AutomationAction) -> ConfirmationGrant:
        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(seconds=self.lifetime_seconds)
        self._grants[(plan_id, action.action_id)] = _StoredGrant(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            binding=self._binding(action),
            expires_at=expires_at,
        )
        return ConfirmationGrant(
            plan_id=plan_id,
            action_id=action.action_id,
            token=token,
            expires_at=expires_at,
        )

    def consume(self, plan_id: str, action: AutomationAction, token: str | None) -> None:
        stored = self._grants.get((plan_id, action.action_id))
        if stored is None or token is None:
            raise AutomationError(AutomationErrorCode.CONFIRMATION_REQUIRED, "Exact action confirmation is required.")
        if stored.consumed or stored.expires_at <= datetime.now(UTC):
            raise AutomationError(AutomationErrorCode.CONFIRMATION_EXPIRED, "Confirmation expired or was already used.")
        supplied = hashlib.sha256(token.encode()).hexdigest()
        if not secrets.compare_digest(supplied, stored.token_hash) or stored.binding != self._binding(action):
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Confirmation does not match this action.")
        stored.consumed = True

    def cancel_all(self) -> None:
        self._grants.clear()
