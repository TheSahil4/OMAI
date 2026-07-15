const configuredApiBaseUrl: unknown = import.meta.env.VITE_API_BASE_URL;
const API_BASE_URL =
  typeof configuredApiBaseUrl === "string" && configuredApiBaseUrl.length > 0
    ? configuredApiBaseUrl
    : "http://127.0.0.1:8000";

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
