from __future__ import annotations

import asyncio
import logging
from collections import deque
from contextlib import suppress
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from app.backend.core.system_log import SystemLog

from .browser import BrowserAgent
from .contracts import (
    ActionPlan,
    ActionResult,
    ActionType,
    AutomationAction,
    AutomationError,
    AutomationErrorCode,
    ExecutionRecord,
    PlanStatus,
)
from .desktop import DesktopAgent
from .filesystem import SafeFilesystem
from .monitor import WatchdogManager
from .permissions import ConfirmationStore
from .planner import AutomationPlanner
from .verifier import ActionVerifier
from .windows import WindowsController


class AutomationExecutor:
    def __init__(
        self,
        planner: AutomationPlanner,
        confirmations: ConfirmationStore,
        browser: BrowserAgent,
        desktop: DesktopAgent,
        filesystem: SafeFilesystem,
        watchers: WatchdogManager,
        windows: WindowsController,
        *,
        enabled: bool = True,
        history_limit: int = 100,
    ) -> None:
        self.planner = planner
        self.confirmations = confirmations
        self.browser = browser
        self.desktop = desktop
        self.filesystem = filesystem
        self.watchers = watchers
        self.windows = windows
        self.verifier = ActionVerifier()
        self.enabled = enabled
        self.history: deque[ExecutionRecord] = deque(maxlen=history_limit)
        self._records: dict[str, ExecutionRecord] = {}
        self._active_task: asyncio.Task[Any] | None = None
        self._cancel = asyncio.Event()
        self._resume = asyncio.Event()
        self._resume.set()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._watcher_task: asyncio.Task[None] | None = None
        self.system_log = SystemLog(__name__)

    async def execute(self, plan_id: str, tokens: dict[str, str] | None = None) -> ExecutionRecord:
        if not self.enabled:
            raise AutomationError(AutomationErrorCode.AUTOMATION_DISABLED, "Automation is disabled.")
        if self._active_task is not None and not self._active_task.done():
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Another automation plan is running.")
        plan = self.planner.get(plan_id)
        tokens = tokens or {}
        for action in plan.actions:
            if action.requires_confirmation:
                self.confirmations.consume(plan.plan_id, action, tokens.get(action.action_id))
        self._cancel.clear()
        self._resume.set()
        self.desktop.reset()
        self.browser.reset()
        self._active_task = asyncio.current_task()
        record = ExecutionRecord(plan_id=plan.plan_id, status=PlanStatus.RUNNING)
        self._records[record.execution_id] = record
        self.planner.save(plan.model_copy(update={"status": PlanStatus.RUNNING}))
        await self._emit("execution_started", {"execution_id": record.execution_id, "plan_id": plan.plan_id})
        try:
            results: list[ActionResult] = []
            for action in plan.actions:
                await self._resume.wait()
                self._check_cancelled()
                record = record.model_copy(update={"current_action_id": action.action_id, "results": results})
                self._records[record.execution_id] = record
                await self._emit(
                    "action_started",
                    {
                        "execution_id": record.execution_id,
                        "action_id": action.action_id,
                        "action_type": action.action_type,
                    },
                )
                result = await self._run_with_retries(plan, action)
                results.append(result)
                await self._emit(
                    "action_completed" if result.success else "action_failed",
                    {"execution_id": record.execution_id, "action_id": action.action_id, "success": result.success},
                )
                if not result.success:
                    raise AutomationError(
                        result.error_code or AutomationErrorCode.VERIFICATION_FAILED,
                        result.error_message or "Action failed.",
                    )
            finished = datetime.now(UTC)
            record = record.model_copy(
                update={
                    "status": PlanStatus.COMPLETED,
                    "current_action_id": None,
                    "results": results,
                    "summary": f"Completed {len(results)} verified automation actions.",
                    "finished_at": finished,
                }
            )
            self.planner.save(plan.model_copy(update={"status": PlanStatus.COMPLETED}))
            return record
        except asyncio.CancelledError:
            record = self._cancelled_record(record)
            self.planner.save(plan.model_copy(update={"status": PlanStatus.CANCELLED}))
            return record
        except AutomationError as exc:
            status = (
                PlanStatus.CANCELLED
                if exc.code in {AutomationErrorCode.ACTION_CANCELLED, AutomationErrorCode.EMERGENCY_STOP}
                else PlanStatus.FAILED
            )
            record = record.model_copy(update={"status": status, "summary": str(exc), "finished_at": datetime.now(UTC)})
            self.planner.save(plan.model_copy(update={"status": status}))
            return record
        finally:
            self._records[record.execution_id] = record
            self.history.appendleft(record)
            self._active_task = None
            await self._emit("execution_finished", {"execution_id": record.execution_id, "status": record.status})

    async def _run_with_retries(self, plan: ActionPlan, action: AutomationAction) -> ActionResult:
        started_at = datetime.now(UTC)
        started = perf_counter()
        last_error: AutomationError | None = None
        attempts = 0
        for attempts in range(1, action.retry_policy.max_attempts + 1):
            self._check_cancelled()
            try:
                output, verification, frame_id = await asyncio.wait_for(
                    self._dispatch(action),
                    timeout=action.timeout_seconds,
                )
                finished = datetime.now(UTC)
                self.system_log.event(
                    "automation_action_completed",
                    metadata={
                        "plan_id": plan.plan_id,
                        "action_id": action.action_id,
                        "action_type": action.action_type,
                        "risk_level": action.risk_level,
                        "confirmation_required": action.requires_confirmation,
                        "duration_ms": (perf_counter() - started) * 1_000,
                        "verified": True,
                        "target_frame_id": frame_id,
                    },
                )
                return ActionResult(
                    action_id=action.action_id,
                    success=True,
                    started_at=started_at,
                    finished_at=finished,
                    duration_ms=(perf_counter() - started) * 1_000,
                    attempts=attempts,
                    output=output,
                    verification=verification,
                    screenshot_frame_id=frame_id,
                )
            except TimeoutError:
                last_error = AutomationError(AutomationErrorCode.ACTION_CANCELLED, "Action timed out.")
            except AutomationError as exc:
                last_error = exc
                if exc.code in {
                    AutomationErrorCode.ACTION_NOT_ALLOWED,
                    AutomationErrorCode.TARGET_AMBIGUOUS,
                    AutomationErrorCode.TARGET_NOT_FOUND,
                    AutomationErrorCode.TARGET_STALE,
                    AutomationErrorCode.EMERGENCY_STOP,
                }:
                    break
            if attempts < action.retry_policy.max_attempts:
                await asyncio.sleep(action.retry_policy.delay_seconds)
        finished = datetime.now(UTC)
        assert last_error is not None
        self.system_log.event(
            "automation_action_failed",
            level=logging.ERROR,
            metadata={
                "plan_id": plan.plan_id,
                "action_id": action.action_id,
                "action_type": action.action_type,
                "risk_level": action.risk_level,
                "error_code": last_error.code,
            },
        )
        return ActionResult(
            action_id=action.action_id,
            success=False,
            started_at=started_at,
            finished_at=finished,
            duration_ms=(perf_counter() - started) * 1_000,
            attempts=attempts,
            error_code=last_error.code,
            error_message=str(last_error),
        )

    async def _dispatch(self, action: AutomationAction) -> tuple[dict[str, Any], dict[str, Any], str | None]:
        kind = action.action_type
        if kind.value.startswith("browser_") or kind is ActionType.VERIFY:
            output, verification = await self.browser.execute(action)
            return output, verification, None
        if kind is ActionType.WAIT:
            await asyncio.sleep(min(float(action.parameters.get("seconds", 1)), action.timeout_seconds))
            return {"waited": True}, {"completed": True}, None
        if kind is ActionType.DESKTOP_OPEN_APP:
            pid = await asyncio.to_thread(
                self.windows.open_app,
                str(action.parameters.get("alias", "")),
                str(action.parameters["path"]) if "path" in action.parameters else None,
            )
            output = {"pid": pid}
            return output, self.verifier.verify(action, output), None
        if kind is ActionType.DESKTOP_FOCUS_WINDOW:
            title = action.target.window_title if action.target else ""
            await asyncio.to_thread(self.windows.focus, title or "")
            return {"title": title}, {"active_window": self.windows.active_title() == title}, None
        if kind is ActionType.DESKTOP_CLOSE_WINDOW:
            title = action.target.window_title if action.target else ""
            await asyncio.to_thread(self.windows.state, title or "", "close")
            return {"title": title}, {"closed": True}, None
        if kind.value.startswith("desktop_"):
            return await asyncio.to_thread(self._desktop_action, action)
        if kind.value.startswith("filesystem_"):
            return await asyncio.to_thread(self._filesystem_action, action)
        raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Unsupported automation action.")

    def _desktop_action(self, action: AutomationAction) -> tuple[dict[str, Any], dict[str, Any], str | None]:
        before = self.desktop.screenshot_frame() if self.desktop.screenshot_before else None
        if action.action_type is ActionType.DESKTOP_MOVE:
            output = self.desktop.move(int(action.parameters["x"]), int(action.parameters["y"]))
        elif action.action_type in {
            ActionType.DESKTOP_CLICK,
            ActionType.DESKTOP_DOUBLE_CLICK,
            ActionType.DESKTOP_RIGHT_CLICK,
        }:
            if action.target is None or action.target.vision_target is None:
                raise AutomationError(
                    AutomationErrorCode.TARGET_NOT_FOUND, "A Stage 15 target is required for desktop clicks."
                )
            mode = {
                ActionType.DESKTOP_CLICK: "click",
                ActionType.DESKTOP_DOUBLE_CLICK: "double",
                ActionType.DESKTOP_RIGHT_CLICK: "right",
            }[action.action_type]
            output = self.desktop.click_target(action.target.vision_target, mode)
        elif action.action_type is ActionType.DESKTOP_TYPE:
            output = self.desktop.type_text(str(action.parameters.get("text", "")))
        elif action.action_type is ActionType.DESKTOP_HOTKEY:
            output = self.desktop.hotkey([str(value) for value in action.parameters.get("keys", [])])
        elif action.action_type is ActionType.DESKTOP_SCROLL:
            output = self.desktop.scroll(int(action.parameters.get("amount", -3)))
        else:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Unsupported desktop action.")
        after = (
            self.desktop.screenshot_frame()
            if self.desktop.screenshot_after and action.action_type is not ActionType.DESKTOP_MOVE
            else None
        )
        output.update({"before_frame_id": before, "after_frame_id": after})
        return (
            output,
            self.verifier.verify(action, output),
            str(output.get("frame_id") or after or before or "") or None,
        )

    def _filesystem_action(self, action: AutomationAction) -> tuple[dict[str, Any], dict[str, Any], None]:
        path = action.target.path if action.target else None
        if action.action_type is ActionType.FILESYSTEM_LIST:
            if not path:
                raise AutomationError(AutomationErrorCode.PATH_NOT_ALLOWED, "List path is required.")
            items = self.filesystem.list(
                path, str(action.parameters["search"]) if "search" in action.parameters else None
            )
            return {"items": items, "count": len(items)}, {"listed": True}, None
        if action.action_type is ActionType.FILESYSTEM_CREATE_FOLDER:
            target = self.filesystem.create_folder(path or "")
            output = {"path": str(target)}
        elif action.action_type is ActionType.FILESYSTEM_COPY:
            target = self.filesystem.copy(str(action.parameters["source"]), str(action.parameters["destination"]))
            output = {"destination": str(target)}
        elif action.action_type is ActionType.FILESYSTEM_MOVE:
            target = self.filesystem.move(str(action.parameters["source"]), str(action.parameters["destination"]))
            output = {"destination": str(target)}
        elif action.action_type is ActionType.FILESYSTEM_RENAME:
            target = self.filesystem.rename(path or "", str(action.parameters["name"]))
            output = {"destination": str(target)}
        elif action.action_type is ActionType.FILESYSTEM_DELETE:
            original = str(self.filesystem.resolve(path or "", must_exist=True))
            self.filesystem.recycle(original)
            output = {"path": original}
        elif action.action_type is ActionType.FILESYSTEM_WATCH:
            watcher = self.watchers.start(path or "", bool(action.parameters.get("recursive", False)))
            output = {"watcher_id": watcher.watcher_id, "path": str(watcher.path)}
            return output, {"watching": True}, None
        else:
            raise AutomationError(AutomationErrorCode.ACTION_NOT_ALLOWED, "Unsupported filesystem action.")
        return output, self.verifier.verify(action, output), None

    def _check_cancelled(self) -> None:
        if self._cancel.is_set():
            raise AutomationError(AutomationErrorCode.ACTION_CANCELLED, "Automation execution cancelled.")

    async def cancel(self, emergency: bool = False) -> bool:
        self._cancel.set()
        self._resume.set()
        self.browser.cancel()
        self.desktop.emergency_stop()
        self.confirmations.cancel_all()
        self.planner.cancel_all()
        task = self._active_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        await self._emit("emergency_stop" if emergency else "cancelled", {"emergency": emergency})
        return task is not None

    async def emergency_stop(self) -> bool:
        return await self.cancel(emergency=True)

    async def pause(self) -> bool:
        active = self._active_task is not None and not self._active_task.done()
        if active:
            self._resume.clear()
            await self._emit("paused", {})
        return active

    async def resume(self) -> bool:
        paused = not self._resume.is_set()
        self._resume.set()
        if paused:
            await self._emit("resumed", {})
        return paused

    def get_execution(self, execution_id: str) -> ExecutionRecord | None:
        return self._records.get(execution_id)

    def recent(self) -> list[ExecutionRecord]:
        return list(self.history)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.add(queue)
        if self._watcher_task is None or self._watcher_task.done():
            self._watcher_task = asyncio.get_running_loop().create_task(self._pump_watcher_events())
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    async def _emit(self, event: str, payload: dict[str, Any]) -> None:
        message = {"event": event, "timestamp": datetime.now(UTC).isoformat(), **payload}
        for subscriber in list(self._subscribers):
            with suppress(asyncio.QueueFull):
                subscriber.put_nowait(message)

    async def _pump_watcher_events(self) -> None:
        while True:
            event = await asyncio.to_thread(self.watchers.poll, 0.25)
            if event is not None:
                await self._emit("filesystem_changed", event)

    @staticmethod
    def _cancelled_record(record: ExecutionRecord) -> ExecutionRecord:
        return record.model_copy(
            update={
                "status": PlanStatus.CANCELLED,
                "summary": "Automation cancelled.",
                "finished_at": datetime.now(UTC),
            }
        )

    async def shutdown(self) -> None:
        await self.cancel()
        if self._watcher_task is not None:
            self._watcher_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._watcher_task
            self._watcher_task = None
        self.watchers.shutdown()
        await self.browser.close()
