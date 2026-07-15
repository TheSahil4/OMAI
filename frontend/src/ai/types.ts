export type AIServiceState =
  | "UNAVAILABLE"
  | "UNLOADED"
  | "LOADING"
  | "READY"
  | "BUSY"
  | "DEGRADED"
  | "ERROR"
  | "UNLOADING";

export interface ResourceStatus {
  service_status: AIServiceState;
  loaded_model: string | null;
  queue_depth: number;
  estimated_vram_pressure: number | null;
  recent_latency_ms: number | null;
  can_accept: boolean;
  capabilities: string[];
}

export interface QueuedEmbeddingResult {
  status: "QUEUED";
  vector: null;
  requestId: string;
  retryable: true;
}

export interface RoutingContext {
  privacyPreference?: "local_only" | "cloud_only" | "balanced";
  offlineOnly?: boolean;
  routingPreference?: "local" | "cloud" | "auto";
  requiredContextTokens?: number;
  complexity?: "low" | "medium" | "high";
  costPolicy?: "local_only" | "balanced" | "quality";
  signal?: AbortSignal;
}

export interface RetrievalDocument {
  id: string;
  text: string;
  retrievalScore: number;
  metadata?: Record<string, unknown>;
}
