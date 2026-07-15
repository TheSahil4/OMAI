const configuredApiBaseUrl: unknown = import.meta.env.VITE_API_BASE_URL;
export const API_BASE_URL =
  typeof configuredApiBaseUrl === "string" && configuredApiBaseUrl.length > 0
    ? configuredApiBaseUrl
    : "http://127.0.0.1:8000";
const WEBSOCKET_BASE_URL = API_BASE_URL.replace(/^http/, "ws");

export interface HealthStatus {
  status: "ok" | "ready";
}

export async function fetchLiveness(
  signal?: AbortSignal,
): Promise<HealthStatus> {
  const response = await fetch(`${API_BASE_URL}/health/live`, {
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new Error(
      `Backend health request failed with status ${response.status}`,
    );
  }
  return (await response.json()) as HealthStatus;
}

export async function requestAI<T>(
  path: string,
  options: {
    method?: "GET" | "POST";
    body?: unknown;
    signal?: AbortSignal;
    timeoutMs?: number;
  } = {},
): Promise<T> {
  const timeout = AbortSignal.timeout(options.timeoutMs ?? 45_000);
  const signal =
    options.signal === undefined
      ? timeout
      : AbortSignal.any([options.signal, timeout]);
  const response = await fetch(`${API_BASE_URL}/api/v1/ai${path}`, {
    method: options.method ?? "GET",
    headers:
      options.body === undefined
        ? { Accept: "application/json" }
        : {
            Accept: "application/json",
            "Content-Type": "application/json",
          },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal,
  });
  if (!response.ok)
    throw new Error(`AI service request failed with status ${response.status}`);
  return (await response.json()) as T;
}

export class AIRequestError extends Error {
  constructor(
    message: string,
    public readonly status: number | null,
    public readonly code: string,
  ) {
    super(message);
    this.name = "AIRequestError";
  }
}

export async function requestAIStream<T>(
  path: string,
  body: unknown,
  onChunk: (chunk: T) => void,
  options: { signal?: AbortSignal; timeoutMs?: number } = {},
): Promise<void> {
  const timeout = AbortSignal.timeout(options.timeoutMs ?? 60_000);
  const signal =
    options.signal === undefined
      ? timeout
      : AbortSignal.any([options.signal, timeout]);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/v1/ai${path}`, {
      method: "POST",
      headers: {
        Accept: "application/x-ndjson",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
      signal,
    });
  } catch {
    const code = options.signal?.aborted
      ? "REQUEST_CANCELLED"
      : timeout.aborted
        ? "REQUEST_TIMEOUT"
        : "CONNECTION_FAILED";
    throw new AIRequestError("AI transport is unavailable", null, code);
  }
  if (!response.ok) {
    const code =
      response.status === 401 || response.status === 403
        ? "AUTHENTICATION_FAILED"
        : response.status === 429
          ? "QUEUE_FULL"
          : response.status === 503
            ? "RUNTIME_UNAVAILABLE"
            : "SERVER_ERROR";
    throw new AIRequestError("AI request was rejected", response.status, code);
  }
  if (response.body === null)
    throw new AIRequestError(
      "AI stream is unavailable",
      response.status,
      "INVALID_RESPONSE",
    );

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      let readResult: ReadableStreamReadResult<Uint8Array>;
      try {
        readResult = await reader.read();
      } catch {
        throw new AIRequestError(
          "AI stream was interrupted",
          response.status,
          signal.aborted ? "REQUEST_CANCELLED" : "STREAM_INTERRUPTED",
        );
      }
      const { done, value } = readResult;
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split("\n");
      buffer = done ? "" : (lines.pop() ?? "");
      for (const line of lines) {
        if (!line.trim()) continue;
        let parsed: unknown;
        try {
          parsed = JSON.parse(line);
        } catch {
          throw new AIRequestError(
            "AI stream returned malformed data",
            response.status,
            "INVALID_RESPONSE",
          );
        }
        onChunk(parsed as T);
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }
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
