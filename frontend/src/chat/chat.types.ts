export type ChatRole = "user" | "assistant" | "system";
export type ChatMessageStatus =
  "pending" | "streaming" | "complete" | "failed" | "cancelled";
export type ChatConnectionState =
  | "CONNECTING"
  | "CONNECTED"
  | "RECONNECTING"
  | "DEGRADED"
  | "DISCONNECTED"
  | "SANDBOX"
  | "ERROR";

export interface ChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  createdAt: string;
  status?: ChatMessageStatus;
  errorCode?: string;
  requestId?: string;
}

export interface ChatRequest {
  requestId: string;
  sessionId?: string;
  messages: Array<{ role: ChatRole; content: string }>;
  stream: boolean;
  metadata: { source: "control-plane-chat" | "voice-chat" };
}

export interface ChatStreamChunk {
  request_id: string;
  runtime: string;
  model_id: string;
  sequence: number;
  text: string;
  done: boolean;
  finish_reason: string | null;
  error: {
    code: string;
    user_message: string;
    fallback_allowed: boolean;
  } | null;
}

export interface ChatHealth {
  connection: ChatConnectionState;
  runtimeLabel: string | null;
}

export interface ChatResult {
  provider: "local" | "cloud";
  text: string;
}
