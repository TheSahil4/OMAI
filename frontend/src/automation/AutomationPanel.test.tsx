// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AutomationPanel } from "./AutomationPanel";
import type {
  ActionPlan,
  AutomationClient,
  AutomationHealth,
  ExecutionRecord,
} from "./AutomationService";

const health: AutomationHealth = {
  status: "READY",
  enabled: true,
  playwright: "READY",
  chromium: "READY",
  pyautogui: "READY",
  display_access: "READY",
  vision: "READY",
  window_control: "READY",
  filesystem: "READY",
  watchdog: "READY",
  emergency_stop: "READY",
};

const plan: ActionPlan = {
  plan_id: "plan-1",
  request_id: "request-1",
  source: "frontend",
  goal: "Fill the local form",
  actions: [
    {
      action_id: "action-1",
      action_type: "browser_fill",
      parameters: { value: "public text" },
      target: { url: "http://127.0.0.1/form", name: "Public name" },
      expected_result: { value_changed: true },
      timeout_seconds: 30,
      risk_level: "MEDIUM",
      requires_confirmation: true,
      status: "PENDING",
      error: null,
    },
  ],
  risk_level: "MEDIUM",
  requires_confirmation: true,
  status: "AWAITING_CONFIRMATION",
  created_at: "2026-07-31T00:00:00Z",
  expires_at: "2026-07-31T00:01:00Z",
};

const execution: ExecutionRecord = {
  execution_id: "execution-1",
  plan_id: "plan-1",
  status: "COMPLETED",
  current_action_id: null,
  results: [
    {
      action_id: "action-1",
      success: true,
      verification: { value_changed: true },
      error_code: null,
      error_message: null,
    },
  ],
  summary: "Completed one verified action.",
  started_at: "2026-07-31T00:00:00Z",
  finished_at: "2026-07-31T00:00:01Z",
};

function service(overrides: Partial<AutomationClient> = {}): AutomationClient {
  return {
    health: vi.fn().mockResolvedValue(health),
    plan: vi.fn().mockResolvedValue(plan),
    confirm: vi.fn().mockResolvedValue({ token: "bound-token" }),
    execute: vi.fn().mockResolvedValue(execution),
    cancel: vi.fn().mockResolvedValue(undefined),
    emergencyStop: vi.fn().mockResolvedValue(undefined),
    history: vi.fn().mockResolvedValue([]),
    watchers: vi.fn().mockResolvedValue([]),
    addWatcher: vi.fn().mockResolvedValue({ watcher_id: "watch-1", path: "C:\\safe", recursive: false }),
    removeWatcher: vi.fn().mockResolvedValue(undefined),
    events: vi.fn(() => vi.fn()),
    ...overrides,
  };
}

afterEach(cleanup);

describe("AutomationPanel", () => {
  it("generates a plan, shows risk, binds confirmation, executes, and renders verification", async () => {
    const execute = vi.fn<AutomationClient["execute"]>().mockResolvedValue(execution);
    const client = service({ execute });
    render(<AutomationPanel service={client} />);
    expect(screen.getByText(/Passwords, OTPs, CAPTCHA and UAC approval are blocked/i)).toBeTruthy();
    await screen.findByText("Browser: READY");
    fireEvent.change(screen.getByLabelText("Automation task"), { target: { value: plan.goal } });
    fireEvent.click(screen.getByRole("button", { name: "Generate Plan" }));
    await screen.findByTestId("automation-plan");
    expect(screen.getByText("MEDIUM RISK")).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Execute" }).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Confirm exact action" }));
    await screen.findByText("Confirmed for this action");
    fireEvent.click(screen.getByRole("button", { name: "Execute" }));
    await screen.findByTestId("automation-verification");
    expect(execute).toHaveBeenCalledWith("plan-1", { "action-1": "bound-token" });
    expect(screen.getByText("1/1 actions verified")).toBeTruthy();
  });

  it("supports cancel, emergency stop, progress events, history, and watcher controls", async () => {
    const cancel = vi.fn().mockResolvedValue(undefined);
    const emergencyStop = vi.fn().mockResolvedValue(undefined);
    const stopEvents = vi.fn();
    const removeWatcher = vi.fn().mockResolvedValue(undefined);
    const addWatcher = vi.fn((path: string) =>
      Promise.resolve({ watcher_id: "watch-new", path, recursive: false }),
    );
    const client = service({
      cancel,
      emergencyStop,
      history: vi.fn().mockResolvedValue([execution]),
      watchers: vi.fn().mockResolvedValue([{ watcher_id: "watch-old", path: "C:\\safe", recursive: false }]),
      addWatcher,
      removeWatcher,
      events: vi.fn((onEvent: (event: Record<string, unknown>) => void) => {
        onEvent({ event: "action_started", action_id: "action-live" });
        return stopEvents;
      }),
    });
    const view = render(<AutomationPanel service={client} />);
    await screen.findByText("Current action: action-live");
    expect(screen.getByText("Completed one verified action.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Automation task"), { target: { value: plan.goal } });
    fireEvent.click(screen.getByRole("button", { name: "Generate Plan" }));
    await screen.findByTestId("automation-plan");
    fireEvent.click(screen.getByRole("button", { name: /^Cancel$/ }));
    await waitFor(() => expect(cancel).toHaveBeenCalled());
    fireEvent.click(screen.getByText("Advanced settings and watched folders"));
    fireEvent.change(screen.getByLabelText("Watch folder"), { target: { value: "C:\\safe\\new" } });
    fireEvent.click(screen.getByRole("button", { name: "Watch folder" }));
    await screen.findByText("C:\\safe\\new");
    fireEvent.click(screen.getAllByRole("button", { name: /^Stop$/ })[0]!);
    await waitFor(() => expect(removeWatcher).toHaveBeenCalledWith("watch-old"));
    fireEvent.click(screen.getByRole("button", { name: "Emergency Stop" }));
    await screen.findByText(/Emergency stop activated/i);
    expect(emergencyStop).toHaveBeenCalled();
    view.unmount();
    expect(stopEvents).toHaveBeenCalled();
    expect(cancel).toHaveBeenCalledTimes(1);
  });

  it("renders unavailable providers and backend, target, and verification errors", async () => {
    const client = service({
      health: vi.fn().mockResolvedValue({ ...health, chromium: "NOT_INSTALLED", pyautogui: "UNAVAILABLE" }),
      plan: vi.fn().mockRejectedValue(new Error("TARGET_STALE: capture a fresh frame")),
    });
    render(<AutomationPanel service={client} />);
    await screen.findByText("Browser: NOT_INSTALLED");
    expect(screen.getByText("Desktop: UNAVAILABLE")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Automation task"), { target: { value: "Click Settings" } });
    fireEvent.click(screen.getByRole("button", { name: "Generate Plan" }));
    expect((await screen.findByRole("alert")).textContent).toContain("TARGET_STALE");
    cleanup();

    render(<AutomationPanel service={service({ health: vi.fn().mockRejectedValue(new Error("Backend offline")) })} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Backend offline");
  });
});
