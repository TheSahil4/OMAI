from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.backend.api import automation as automation_api
from app.backend.automation.browser import BrowserAgent
from app.backend.automation.contracts import (
    ActionTarget,
    ActionType,
    AutomationAction,
    AutomationError,
    AutomationErrorCode,
    PlanRequest,
    PlanStatus,
    RiskLevel,
)
from app.backend.automation.desktop import DesktopAgent, TargetRevalidator
from app.backend.automation.executor import AutomationExecutor
from app.backend.automation.filesystem import SafeFilesystem
from app.backend.automation.monitor import WatchdogManager
from app.backend.automation.permissions import ConfirmationStore, PermissionPolicy
from app.backend.automation.planner import AutomationPlanner
from app.backend.automation.service import AutomationService
from app.backend.core.system_log import SystemLog
from app.backend.vision.contracts import BoundingBox, MonitorDescriptor, TargetDescriptor


def action(kind: ActionType, **parameters: Any) -> AutomationAction:
    return AutomationAction(action_type=kind, parameters=parameters)


def test_action_schema_risk_and_blocked_policy() -> None:
    policy = PermissionPolicy()
    assert policy.validate(action(ActionType.BROWSER_NAVIGATE)).risk_level is RiskLevel.LOW
    medium = policy.validate(action(ActionType.BROWSER_FILL, value="public value"))
    assert medium.risk_level is RiskLevel.MEDIUM and medium.requires_confirmation
    assert policy.validate(action(ActionType.FILESYSTEM_DELETE)).risk_level is RiskLevel.HIGH
    with pytest.raises(AutomationError) as blocked:
        policy.validate(action(ActionType.BROWSER_FILL, field="password", value="secret"))
    assert blocked.value.code is AutomationErrorCode.ACTION_NOT_ALLOWED


def test_confirmation_is_bound_expiring_and_single_use() -> None:
    store = ConfirmationStore(lifetime_seconds=60)
    original = action(ActionType.BROWSER_FILL, value="OMAI")
    grant = store.grant("plan", original)
    changed = original.model_copy(update={"parameters": {"value": "different"}})
    with pytest.raises(AutomationError):
        store.consume("plan", changed, grant.token)
    store.consume("plan", original, grant.token)
    with pytest.raises(AutomationError) as replay:
        store.consume("plan", original, grant.token)
    assert replay.value.code is AutomationErrorCode.CONFIRMATION_EXPIRED

    expired = ConfirmationStore(lifetime_seconds=0)
    old = expired.grant("plan", original)
    with pytest.raises(AutomationError) as timeout:
        expired.consume("plan", original, old.token)
    assert timeout.value.code is AutomationErrorCode.CONFIRMATION_EXPIRED


def test_planner_expiry_and_deterministic_goals(tmp_path: Path) -> None:
    planner = AutomationPlanner(PermissionPolicy(), tmp_path)
    plan = planner.create(PlanRequest(goal="Open http://127.0.0.1:9000"))
    assert plan.actions[0].action_type is ActionType.BROWSER_NAVIGATE
    assert plan.risk_level is RiskLevel.LOW
    stale = plan.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    planner.save(stale)
    with pytest.raises(AutomationError) as expired:
        planner.get(plan.plan_id)
    assert expired.value.code is AutomationErrorCode.PLAN_EXPIRED


def test_allowed_roots_traversal_conflict_and_filesystem(tmp_path: Path) -> None:
    root = tmp_path / "sandbox"
    fs = SafeFilesystem([root])
    folder = fs.create_folder(str(root / "notes"))
    source = folder / "one.txt"
    source.write_text("safe", encoding="utf-8")
    copied = fs.copy(str(source), str(root / "copy.txt"))
    assert copied.read_text(encoding="utf-8") == "safe"
    moved = fs.move(str(copied), str(root / "moved.txt"))
    renamed = fs.rename(str(moved), "renamed.txt")
    assert renamed.is_file() and fs.list(str(root), "*.txt")
    with pytest.raises(AutomationError) as conflict:
        fs.copy(str(source), str(renamed))
    assert conflict.value.code is AutomationErrorCode.FILE_CONFLICT
    with pytest.raises(AutomationError) as traversal:
        fs.list(str(tmp_path.parent))
    assert traversal.value.code is AutomationErrorCode.PATH_NOT_ALLOWED


def test_watchdog_is_bounded_debounced_and_stops(tmp_path: Path) -> None:
    root = tmp_path / "watch"
    fs = SafeFilesystem([root])
    manager = WatchdogManager(fs, queue_size=3)
    watcher = manager.start(str(root))
    (root / "event.txt").write_text("one", encoding="utf-8")
    (root / "event.txt").write_text("two", encoding="utf-8")
    deadline = time.monotonic() + 3
    events: list[dict[str, object]] = []
    while time.monotonic() < deadline and not events:
        event = manager.poll(0.2)
        if event:
            events.append(event)
    assert events and manager.events.qsize() <= 3
    assert events[0]["change_type"] in {"created", "modified", "opened", "closed"}
    assert manager.stop(watcher.watcher_id)
    assert manager.list() == []


class FakeCapture:
    def monitors(self) -> list[MonitorDescriptor]:
        return [MonitorDescriptor(monitor_id=1, name="Display 1", x=0, y=0, width=800, height=600)]


class FakeVision:
    enabled = True
    capture_service = FakeCapture()

    def __init__(self, candidates: list[TargetDescriptor] | None = None) -> None:
        self.candidates = candidates or []

    def capture(self, monitor_id: int) -> tuple[object, int]:
        return object(), monitor_id

    def analyze_image(self, image: object, **kwargs: object) -> Any:
        return SimpleNamespace(elements=self.candidates, image_width=800, image_height=600, frame_id="fresh-frame")


def target(*, age_ms: int = 0, confidence: float = 0.9, x: int = 100, label: str = "Settings") -> TargetDescriptor:
    return TargetDescriptor(
        target_id="target-1",
        target_type="button",
        label=label,
        text=label,
        bounding_box=BoundingBox(x=x, y=100, width=100, height=40),
        center_x=x + 50,
        center_y=120,
        monitor_id=1,
        confidence=confidence,
        z_order=0,
        visible=True,
        frame_id="old-frame",
        captured_at=datetime.now(UTC) - timedelta(milliseconds=age_ms),
    )


def test_target_age_confidence_bounds_and_ambiguity() -> None:
    current = target()
    assert TargetRevalidator(FakeVision(), max_age_ms=1_500).validate(current)[:2] == (150, 120)  # type: ignore[arg-type]
    with pytest.raises(AutomationError) as confidence:
        TargetRevalidator(FakeVision()).validate(target(confidence=0.2))  # type: ignore[arg-type]
    assert confidence.value.code is AutomationErrorCode.TARGET_NOT_FOUND
    with pytest.raises(AutomationError) as bounds:
        TargetRevalidator(FakeVision()).validate(target(x=790))  # type: ignore[arg-type]
    assert bounds.value.code is AutomationErrorCode.TARGET_OUT_OF_BOUNDS
    duplicate = target(age_ms=0)
    vision = FakeVision([duplicate, duplicate.model_copy(update={"target_id": "target-2"})])
    with pytest.raises(AutomationError) as ambiguous:
        TargetRevalidator(vision, max_age_ms=1).validate(target(age_ms=5_000))  # type: ignore[arg-type]
    assert ambiguous.value.code is AutomationErrorCode.TARGET_AMBIGUOUS


class FakeGUI:
    FAILSAFE = False

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def moveTo(self, x: int, y: int, duration: float) -> None:  # noqa: N802
        self.calls.append(("move", (x, y, duration)))

    def click(self) -> None:
        self.calls.append(("click", None))

    def doubleClick(self) -> None:  # noqa: N802
        self.calls.append(("double", None))

    def rightClick(self) -> None:  # noqa: N802
        self.calls.append(("right", None))

    def write(self, text: str, interval: float) -> None:
        self.calls.append(("write", (text, interval)))

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", keys))

    def scroll(self, amount: int) -> None:
        self.calls.append(("scroll", amount))


def test_pyautogui_mocked_actions_keep_failsafe() -> None:
    gui = FakeGUI()
    desktop = DesktopAgent(TargetRevalidator(FakeVision()), module=gui)  # type: ignore[arg-type]
    desktop.move(10, 20)
    desktop.click_target(target())
    desktop.type_text("safe text")
    desktop.hotkey(["ctrl", "a"])
    desktop.scroll(-3)
    assert gui.FAILSAFE is True
    assert {name for name, _ in gui.calls} >= {"move", "click", "write", "hotkey", "scroll"}
    desktop.emergency_stop()
    with pytest.raises(AutomationError) as stopped:
        desktop.move(1, 1)
    assert stopped.value.code is AutomationErrorCode.EMERGENCY_STOP


def test_playwright_local_page_multitab_download_and_cleanup(tmp_path: Path) -> None:
    asyncio.run(_playwright_local_page_multitab_download_and_cleanup(tmp_path))


async def _playwright_local_page_multitab_download_and_cleanup(tmp_path: Path) -> None:
    html = tmp_path / "page.html"
    html.write_text(
        """<!doctype html><html><body><main><label>Name <input id='name'></label>
        <label>Choice <select id='choice'><option value='a'>A</option><option value='b'>B</option></select></label>
        <button id='go' onclick=\"document.querySelector('#result').textContent='Done'\">Go</button>
        <p id='result'></p><a id='download' download='sample.txt'
        href='data:text/plain,OMAI'>Download</a></main></body></html>""",
        encoding="utf-8",
    )
    agent = BrowserAgent(tmp_path / "profile", tmp_path / "downloads", headless=True)
    try:
        navigate = AutomationAction(
            action_type=ActionType.BROWSER_NAVIGATE,
            target=ActionTarget(url=html.as_uri()),
            expected_result={"url_contains": "page.html"},
        )
        _, verified = await agent.execute(navigate)
        assert verified["matched"]
        await agent.execute(
            AutomationAction(
                action_type=ActionType.BROWSER_FILL,
                target=ActionTarget(label="Name"),
                parameters={"value": "OMAI"},
            )
        )
        await agent.execute(
            AutomationAction(
                action_type=ActionType.BROWSER_SELECT,
                target=ActionTarget(selector="#choice"),
                parameters={"value": "b"},
            )
        )
        await agent.execute(
            AutomationAction(action_type=ActionType.BROWSER_CLICK, target=ActionTarget(role="button", name="Go"))
        )
        extracted, _ = await agent.execute(
            AutomationAction(action_type=ActionType.BROWSER_EXTRACT, target=ActionTarget(selector="#result"))
        )
        assert extracted["text"] == "Done"
        _, tab_verified = await agent.execute(
            AutomationAction(action_type=ActionType.BROWSER_NEW_TAB, target=ActionTarget(url=html.as_uri()))
        )
        assert tab_verified["tab_count_changed"]
        await agent.execute(AutomationAction(action_type=ActionType.BROWSER_SWITCH_TAB, parameters={"index": 0}))
        output, download_verified = await agent.execute(
            AutomationAction(action_type=ActionType.BROWSER_DOWNLOAD, target=ActionTarget(selector="#download"))
        )
        assert download_verified["download_completed"] and Path(output["path"]).read_text() == "OMAI"
        await agent.execute(AutomationAction(action_type=ActionType.BROWSER_SWITCH_TAB, parameters={"index": 1}))
        await agent.execute(AutomationAction(action_type=ActionType.BROWSER_CLOSE_TAB))
    finally:
        await agent.close()
    assert agent._context is None  # noqa: SLF001


class StubBrowser:
    cancel_event = asyncio.Event()

    def reset(self) -> None:
        self.cancel_event.clear()

    def cancel(self) -> None:
        self.cancel_event.set()

    async def close(self) -> None:
        return None

    async def execute(self, action: AutomationAction) -> tuple[dict[str, Any], dict[str, Any]]:
        return {}, {"verified": True}


class StubDesktop:
    screenshot_before = False
    screenshot_after = False

    def reset(self) -> None:
        return None

    def emergency_stop(self) -> None:
        return None


class StubWindows:
    ALIASES = {"notepad": "notepad.exe"}


def executor(tmp_path: Path) -> tuple[AutomationExecutor, AutomationPlanner]:
    fs = SafeFilesystem([tmp_path / "sandbox"])
    planner = AutomationPlanner(PermissionPolicy(), fs.roots[0])
    confirmations = ConfirmationStore()
    value = AutomationExecutor(
        planner,
        confirmations,
        StubBrowser(),  # type: ignore[arg-type]
        StubDesktop(),  # type: ignore[arg-type]
        fs,
        WatchdogManager(fs),
        StubWindows(),  # type: ignore[arg-type]
    )
    return value, planner


def test_executor_cancellation_emergency_and_ordered_events(tmp_path: Path) -> None:
    asyncio.run(_executor_cancellation_emergency_and_ordered_events(tmp_path))


async def _executor_cancellation_emergency_and_ordered_events(tmp_path: Path) -> None:
    value, planner = executor(tmp_path)
    plan = planner.create(
        PlanRequest(
            goal="wait",
            actions=[AutomationAction(action_type=ActionType.WAIT, parameters={"seconds": 5})],
        )
    )
    events = value.subscribe()
    task = asyncio.create_task(value.execute(plan.plan_id))
    await asyncio.sleep(0.05)
    assert await value.emergency_stop()
    record = await task
    assert record.status is PlanStatus.CANCELLED
    names = []
    while not events.empty():
        names.append((await events.get())["event"])
    assert names[0] == "execution_started" and "emergency_stop" in names and names[-1] == "execution_finished"


def test_voice_plan_requires_clear_confirmation_and_executes_exact_action(tmp_path: Path) -> None:
    asyncio.run(_voice_plan_requires_clear_confirmation_and_executes_exact_action(tmp_path))


async def _voice_plan_requires_clear_confirmation_and_executes_exact_action(tmp_path: Path) -> None:
    value, planner = executor(tmp_path)
    service = AutomationService(planner, value, value.confirmations)
    prompt = await service.handle_voice("voice-session", "create a folder named Voice Notes")
    assert "Say confirm" in prompt and "filesystem create folder" in prompt
    assert "Say confirm" in await service.handle_voice("voice-session", "repeat planned action")
    rejected = await service.handle_voice("voice-session", "yes")
    assert rejected.startswith("Confirmation was not accepted")
    completed = await service.handle_voice("voice-session", "confirm")
    assert completed.startswith("Completed 1 verified")
    assert (tmp_path / "sandbox" / "Voice Notes").is_dir()
    assert await service.handle_voice("voice-session", "pause") == "No automation is running."
    assert "stopped" in (await service.handle_voice("voice-session", "cancel everything")).casefold()


def test_watchdog_events_are_broadcast_to_all_sse_subscribers(tmp_path: Path) -> None:
    asyncio.run(_watchdog_events_are_broadcast_to_all_sse_subscribers(tmp_path))


async def _watchdog_events_are_broadcast_to_all_sse_subscribers(tmp_path: Path) -> None:
    value, _ = executor(tmp_path)
    first = value.subscribe()
    second = value.subscribe()
    watcher = value.watchers.start(str(value.filesystem.roots[0]))
    await asyncio.sleep(0.25)
    fixture = value.filesystem.roots[0] / "broadcast.txt"
    fixture.write_text("safe", encoding="utf-8")
    first_event, second_event = await asyncio.gather(
        asyncio.wait_for(first.get(), timeout=3),
        asyncio.wait_for(second.get(), timeout=3),
    )
    assert first_event["event"] == second_event["event"] == "filesystem_changed"
    assert first_event["path"] == second_event["path"] == str(fixture)
    assert value.watchers.stop(watcher.watcher_id)
    await value.shutdown()


def test_audit_log_redacts_sensitive_metadata(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    SystemLog("stage16-test").event(
        "audit",
        metadata={"action_id": "a1", "password": "hidden", "text": "private", "risk_level": "HIGH"},
    )
    metadata = caplog.records[-1].metadata
    assert metadata == {"action_id": "a1", "risk_level": "HIGH"}


def test_api_plan_health_and_emergency(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    value, planner = executor(tmp_path)
    confirmations = value.confirmations
    service = AutomationService(planner, value, confirmations)
    monkeypatch.setattr(automation_api, "get_automation_service", lambda: service)
    monkeypatch.setattr(service, "health", lambda: SimpleNamespace(model_dump=lambda: {}))
    app = FastAPI()
    app.include_router(automation_api.router)
    client = TestClient(app)
    response = client.post("/api/v1/automation/plan", json={"goal": "scroll down"})
    assert response.status_code == 200 and response.json()["risk_level"] == "LOW"
    assert client.post("/api/v1/automation/emergency-stop").status_code == 200
