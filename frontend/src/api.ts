const configuredApiBaseUrl: unknown = import.meta.env.VITE_API_BASE_URL;
export const API_BASE_URL =
  typeof configuredApiBaseUrl === "string" && configuredApiBaseUrl.length > 0
    ? configuredApiBaseUrl
    : "http://127.0.0.1:8000";
const WEBSOCKET_BASE_URL = API_BASE_URL.replace(/^http/, "ws");

export interface HealthStatus {
  status: "ok" | "ready";
}

export async function fetchLiveness(signal?: AbortSignal): Promise<HealthStatus> {
  const response = await fetch(`${API_BASE_URL}/health/live`, {
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new Error(`Backend health request failed with status ${response.status}`);
  }
  return (await response.json()) as HealthStatus;
}

export async function requestAI<T>(path: string, options: {
  method?: "GET" | "POST";
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
} = {}): Promise<T> {
  const timeout = AbortSignal.timeout(options.timeoutMs ?? 45_000);
  const signal = options.signal === undefined ? timeout : AbortSignal.any([options.signal, timeout]);
  const response = await fetch(`${API_BASE_URL}/api/v1/ai${path}`, {
    method: options.method ?? "GET",
    headers: options.body === undefined ? { Accept: "application/json" } : {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal,
  });
  if (!response.ok) throw new Error(`AI service request failed with status ${response.status}`);
  return (await response.json()) as T;
}

export interface TaskEvent {
  task_id: string;
  event_type: "status" | "token_usage" | "output" | "error" | "completed";
  sequence: number;
  timestamp: string;
  payload: string;
  tokens_consumed: number;
}

export function connectTaskEvents(taskId: string, apiKey?: string): WebSocket {
  const path = `/api/v1/events/tasks/${encodeURIComponent(taskId)}`;
  const url = new URL(`${WEBSOCKET_BASE_URL}${path}`);
  if (apiKey !== undefined) {
    url.searchParams.set("api_key", apiKey);
  }
  return new WebSocket(url);
}
