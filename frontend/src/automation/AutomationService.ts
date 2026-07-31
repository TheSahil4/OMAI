import { API_BASE_URL } from "../api";

export type RiskLevel = "LOW" | "MEDIUM" | "HIGH" | "BLOCKED";

export interface AutomationAction {
  action_id: string;
  action_type: string;
  parameters: Record<string, unknown>;
  target: {
    selector?: string | null;
    role?: string | null;
    name?: string | null;
    label?: string | null;
    text?: string | null;
    url?: string | null;
    path?: string | null;
    window_title?: string | null;
  } | null;
  expected_result: Record<string, unknown>;
  timeout_seconds: number;
  risk_level: RiskLevel;
  requires_confirmation: boolean;
  status: string;
  error: string | null;
}

export interface ActionPlan {
  plan_id: string;
  request_id: string;
  source: string;
  goal: string;
  actions: AutomationAction[];
  risk_level: RiskLevel;
  requires_confirmation: boolean;
  status: string;
  created_at: string;
  expires_at: string;
}

export interface ExecutionRecord {
  execution_id: string;
  plan_id: string;
  status: string;
  current_action_id: string | null;
  results: {
    action_id: string;
    success: boolean;
    verification: Record<string, unknown>;
    error_code: string | null;
    error_message: string | null;
  }[];
  summary: string;
  started_at: string;
  finished_at: string | null;
}

export interface AutomationHealth {
  status: string;
  enabled: boolean;
  playwright: string;
  chromium: string;
  pyautogui: string;
  display_access: string;
  vision: string;
  window_control: string;
  filesystem: string;
  watchdog: string;
  emergency_stop: string;
}

export interface WatcherRecord {
  watcher_id: string;
  path: string;
  recursive: boolean;
}

export interface AutomationClient {
  health(signal?: AbortSignal): Promise<AutomationHealth>;
  plan(goal: string, signal?: AbortSignal): Promise<ActionPlan>;
  confirm(planId: string, actionId: string): Promise<{ token: string }>;
  execute(planId: string, confirmations: Record<string, string>): Promise<ExecutionRecord>;
  cancel(): Promise<void>;
  emergencyStop(): Promise<void>;
  history(signal?: AbortSignal): Promise<ExecutionRecord[]>;
  watchers(signal?: AbortSignal): Promise<WatcherRecord[]>;
  addWatcher(path: string): Promise<WatcherRecord>;
  removeWatcher(id: string): Promise<void>;
  events(onEvent: (event: Record<string, unknown>) => void, onError: () => void): () => void;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/v1/automation${path}`, {
    ...options,
    headers:
      options.body === undefined
        ? { Accept: "application/json", ...options.headers }
        : { "Content-Type": "application/json", ...options.headers },
  });
  if (!response.ok) {
    let message = `Automation request failed (${response.status})`;
    try {
      const payload = (await response.json()) as { detail?: string | { message?: string } };
      message = typeof payload.detail === "string" ? payload.detail : (payload.detail?.message ?? message);
    } catch {
      // The status is sufficient when a proxy returns non-JSON.
    }
    throw new Error(message);
  }
  return (await response.json()) as T;
}

export const automationService: AutomationClient = {
  health: (signal) => request("/health", { signal }),
  plan: (goal, signal) =>
    request("/plan", { method: "POST", body: JSON.stringify({ goal, source: "frontend" }), signal }),
  confirm: (planId, actionId) =>
    request("/confirm", { method: "POST", body: JSON.stringify({ plan_id: planId, action_id: actionId }) }),
  execute: (planId, confirmations) =>
    request("/execute", { method: "POST", body: JSON.stringify({ plan_id: planId, confirmations }) }),
  cancel: async () => {
    await request("/cancel", { method: "POST", body: "{}" });
  },
  emergencyStop: async () => {
    await request("/emergency-stop", { method: "POST", body: "{}" });
  },
  history: (signal) => request("/executions", { signal }),
  watchers: (signal) => request("/watchers", { signal }),
  addWatcher: (path) => request("/watchers", { method: "POST", body: JSON.stringify({ path, recursive: false }) }),
  removeWatcher: async (id) => {
    await request(`/watchers/${encodeURIComponent(id)}`, { method: "DELETE" });
  },
  events(onEvent, onError) {
    const source = new EventSource(`${API_BASE_URL}/api/v1/automation/events`);
    const handler = (event: MessageEvent<string>) => onEvent(JSON.parse(event.data) as Record<string, unknown>);
    for (const name of [
      "connected",
      "execution_started",
      "action_started",
      "action_completed",
      "action_failed",
      "execution_finished",
      "paused",
      "resumed",
      "cancelled",
      "emergency_stop",
      "filesystem_changed",
    ]) {
      source.addEventListener(name, handler as EventListener);
    }
    source.addEventListener("error", onError);
    return () => source.close();
  },
};
