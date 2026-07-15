const configuredApiBaseUrl: unknown = import.meta.env.VITE_API_BASE_URL;
const API_BASE_URL =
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
