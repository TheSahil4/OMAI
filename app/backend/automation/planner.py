from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote_plus

from .contracts import (
    ActionPlan,
    ActionTarget,
    ActionType,
    AutomationAction,
    AutomationError,
    AutomationErrorCode,
    PlanRequest,
    PlanStatus,
    RiskLevel,
    utcnow,
)
from .permissions import PermissionPolicy


class AutomationPlanner:
    def __init__(
        self,
        policy: PermissionPolicy,
        default_root: Path,
        require_medium: bool = True,
        max_retries: int = 2,
    ) -> None:
        self.policy = policy
        self.default_root = default_root
        self.require_medium = require_medium
        self.max_retries = max_retries
        self._plans: dict[str, ActionPlan] = {}

    def create(self, request: PlanRequest) -> ActionPlan:
        actions = request.actions or self._from_goal(request.goal)
        if request.actions is None:
            actions = [
                action.model_copy(
                    update={
                        "retry_policy": action.retry_policy.model_copy(
                            update={"max_attempts": min(3, self.max_retries + 1)}
                        )
                    }
                )
                for action in actions
            ]
        validated = [self.policy.validate(action, self.require_medium) for action in actions]
        risk = max((action.risk_level for action in validated), key=self._risk_rank)
        requires_confirmation = any(action.requires_confirmation for action in validated)
        now = utcnow()
        plan = ActionPlan(
            request_id=request.request_id,
            source=request.source,
            goal=request.goal,
            actions=validated,
            risk_level=risk,
            requires_confirmation=requires_confirmation,
            status=PlanStatus.AWAITING_CONFIRMATION if requires_confirmation else PlanStatus.PENDING,
            created_at=now,
            expires_at=now + timedelta(minutes=5),
        )
        self._plans[plan.plan_id] = plan
        return plan

    def get(self, plan_id: str) -> ActionPlan:
        plan = self._plans.get(plan_id)
        if plan is None:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Automation plan was not found.")
        if plan.expires_at <= utcnow() and plan.status not in {PlanStatus.COMPLETED, PlanStatus.CANCELLED}:
            plan = plan.model_copy(update={"status": PlanStatus.EXPIRED})
            self._plans[plan_id] = plan
            raise AutomationError(AutomationErrorCode.PLAN_EXPIRED, "Automation plan expired.")
        return plan

    def save(self, plan: ActionPlan) -> None:
        self._plans[plan.plan_id] = plan

    def cancel_all(self) -> None:
        for plan_id, plan in list(self._plans.items()):
            if plan.status in {PlanStatus.PENDING, PlanStatus.AWAITING_CONFIRMATION, PlanStatus.RUNNING}:
                self._plans[plan_id] = plan.model_copy(update={"status": PlanStatus.CANCELLED})

    @staticmethod
    def _risk_rank(value: RiskLevel) -> int:
        return {RiskLevel.LOW: 0, RiskLevel.MEDIUM: 1, RiskLevel.HIGH: 2, RiskLevel.BLOCKED: 3}[value]

    def _from_goal(self, goal: str) -> list[AutomationAction]:
        cleaned = " ".join(goal.split()).strip()
        lowered = cleaned.casefold()
        url = re.search(r"https?://[^\s]+", cleaned)
        if lowered in {"stop", "cancel", "cancel everything", "emergency stop"}:
            raise AutomationError(AutomationErrorCode.EMERGENCY_STOP, "Emergency stop requested.")
        if lowered.startswith("scroll"):
            amount = -650 if "up" in lowered else 650
            return [AutomationAction(action_type=ActionType.BROWSER_SCROLL, parameters={"delta_y": amount})]
        if url:
            return [
                AutomationAction(
                    action_type=ActionType.BROWSER_NAVIGATE,
                    target=ActionTarget(url=url.group(0)),
                    expected_result={"url_contains": url.group(0)},
                )
            ]
        search = re.search(r"(?:search(?: for)?|look up)\s+(.+)", cleaned, re.I)
        if search:
            query = search.group(1)
            destination = f"https://www.google.com/search?q={quote_plus(query)}"
            return [
                AutomationAction(
                    action_type=ActionType.BROWSER_NAVIGATE,
                    target=ActionTarget(url=destination),
                    expected_result={"url_contains": "google.com/search"},
                )
            ]
        click = re.search(r"click\s+(?:the\s+)?(.+?)(?:\s+button)?$", cleaned, re.I)
        if click:
            label = click.group(1).strip()
            return [
                AutomationAction(
                    action_type=ActionType.BROWSER_CLICK,
                    target=ActionTarget(role="button", name=label),
                    expected_result={"target_acted": label},
                )
            ]
        create = re.search(r"create (?:a )?folder (?:named |called )?(.+)$", cleaned, re.I)
        if create:
            path = self.default_root / create.group(1).strip(" .'\"")
            return [
                AutomationAction(
                    action_type=ActionType.FILESYSTEM_CREATE_FOLDER,
                    target=ActionTarget(path=str(path)),
                    expected_result={"exists": True},
                )
            ]
        delete = re.search(r"delete (?:the )?(?:file |folder )?(.+)$", cleaned, re.I)
        if delete:
            return [
                AutomationAction(
                    action_type=ActionType.FILESYSTEM_DELETE,
                    target=ActionTarget(path=delete.group(1).strip(" .'\"")),
                    expected_result={"exists": False},
                )
            ]
        app = re.search(r"open (?:the )?(notepad|calculator|explorer|downloads folder)", cleaned, re.I)
        if app:
            alias = "explorer" if "folder" in app.group(1).casefold() else app.group(1).casefold()
            parameters = {"alias": alias}
            if "downloads" in lowered:
                parameters["path"] = str(Path.home() / "Downloads")
            return [AutomationAction(action_type=ActionType.DESKTOP_OPEN_APP, parameters=parameters)]
        raise AutomationError(
            AutomationErrorCode.ACTION_NOT_ALLOWED,
            "The request is not specific enough for deterministic automation planning.",
        )
