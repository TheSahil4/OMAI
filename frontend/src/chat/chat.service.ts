import {
  AIRequestError,
  fetchLiveness,
  requestAI,
  requestAIStream,
} from "../api";
import { HybridRouter } from "../ai/HybridRouter";
import { SystemLog } from "../ai/SystemLog";
import type {
  ChatHealth,
  ChatRequest,
  ChatResult,
  ChatStreamChunk,
} from "./chat.types";

interface ResourceHealth {
  service_status: string;
  loaded_model?: string | null;
  can_accept: boolean;
  service_ready?: boolean;
  inference_ready?: boolean;
}

interface NormalizedInferenceResponse {
  output?: string | null;
  generated_text?: string | null;
  error?: { code?: string; user_message?: string } | null;
}

export class ChatServiceError extends Error {
  constructor(
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ChatServiceError";
  }
}

export interface ChatServiceContract {
  checkHealth(signal?: AbortSignal): Promise<ChatHealth>;
  send(
    request: ChatRequest,
    onChunk: (chunk: ChatStreamChunk) => void,
    signal: AbortSignal,
  ): Promise<ChatResult>;
}

export class ChatService implements ChatServiceContract {
  private readonly router: HybridRouter;

  constructor(private readonly systemLog = new SystemLog()) {
    this.router = new HybridRouter({ systemLog });
  }

  async checkHealth(signal?: AbortSignal): Promise<ChatHealth> {
    try {
      await fetchLiveness(signal);
      const [local, cloud] = await Promise.all([
        this.router.checkLocalServiceHealth(signal) as Promise<ResourceHealth>,
        this.router.checkCloudServiceHealth(signal) as Promise<ResourceHealth>,
      ]);
      const available = [local, cloud].find(
        (health) => health.service_status === "READY" && health.can_accept,
      );
      const activatable =
        local.service_ready === true && local.inference_ready !== true;
      return {
        connection: available ? "CONNECTED" : "DEGRADED",
        runtimeLabel:
          available?.loaded_model ??
          (activatable ? "Preparing local model" : null),
      };
    } catch (error) {
      this.systemLog.failure("chat_health_failed", error, {
        capability: "chat",
      });
      return { connection: "DISCONNECTED", runtimeLabel: null };
    }
  }

  async send(
    request: ChatRequest,
    onChunk: (chunk: ChatStreamChunk) => void,
    signal: AbortSignal,
  ): Promise<ChatResult> {
    const lastUserMessage = [...request.messages]
      .reverse()
      .find((message) => message.role === "user");
    if (lastUserMessage === undefined)
      throw new ChatServiceError(
        "INVALID_REQUEST",
        "A user message is required",
      );
    const decision =
      request.metadata.source === "voice-chat"
        ? { provider: "local" as const }
        : await this.router.evaluateRoute(
            {
              requestId: request.requestId,
              prompt: lastUserMessage.content,
              idempotent: true,
            },
            { signal },
          );
    if (decision.provider === null)
      throw new ChatServiceError(
        "RUNTIME_UNAVAILABLE",
        "No AI runtime is available",
      );

    const payload = {
      request_id: request.requestId,
      messages: request.messages,
      stream: decision.provider === "local",
      idempotent: true,
      metadata: {
        ...request.metadata,
        rag_mode: lastUserMessage.content.trimStart().startsWith("@docs"),
        user_id: "control-plane-user",
        session_id: "control-plane",
      },
      max_tokens: request.metadata.source === "voice-chat" ? 64 : undefined,
      privacy_classification: "PRIVATE",
    };
    if (decision.provider === "local") {
      let text = "";
      let expectedSequence = 0;
      let finished = false;
      await requestAIStream<ChatStreamChunk>(
        "/inference/local/stream",
        payload,
        (chunk) => {
          if (
            chunk.request_id !== request.requestId ||
            chunk.sequence !== expectedSequence
          ) {
            throw new ChatServiceError(
              "INVALID_RESPONSE",
              "The AI stream sequence was invalid",
            );
          }
          if (finished)
            throw new ChatServiceError(
              "INVALID_RESPONSE",
              "The AI stream continued after completion",
            );
          expectedSequence += 1;
          if (chunk.error !== null)
            throw new ChatServiceError(
              chunk.error.code,
              chunk.error.user_message,
            );
          text += chunk.text;
          finished = chunk.done;
          onChunk(chunk);
        },
        { signal },
      );
      if (!finished)
        throw new ChatServiceError(
          "STREAM_INTERRUPTED",
          "The AI stream ended before completion",
        );
      if (!text)
        throw new ChatServiceError(
          "INVALID_RESPONSE",
          "The AI runtime returned no content",
        );
      return { provider: "local", text };
    }

    const result = await requestAI<NormalizedInferenceResponse>(
      "/inference/cloud",
      {
        method: "POST",
        body: payload,
        signal,
        timeoutMs: 60_000,
      },
    );
    if (result.error?.code)
      throw new ChatServiceError(
        result.error.code,
        result.error.user_message ?? "Cloud inference failed",
      );
    const text = result.output ?? result.generated_text;
    if (typeof text !== "string" || text.length === 0) {
      throw new ChatServiceError(
        "INVALID_RESPONSE",
        "The AI runtime returned no content",
      );
    }
    return { provider: "cloud", text };
  }
}

export function normalizeChatError(error: unknown): {
  code: string;
  message: string;
} {
  const code =
    error instanceof ChatServiceError || error instanceof AIRequestError
      ? error.code
      : "UNKNOWN_ERROR";
  const messages: Record<string, string> = {
    AUTHENTICATION_FAILED: "Your session is not authorized for AI requests.",
    CONNECTION_FAILED: "The backend is unreachable. Chat is in Sandbox Mode.",
    INVALID_RESPONSE: "The AI service returned an invalid response.",
    MODEL_LOAD_FAILED: "The configured local model could not be initialized.",
    MODEL_NOT_INSTALLED: "The configured local model is not installed.",
    QUEUE_FULL: "The local AI queue is full. Try again shortly.",
    REQUEST_CANCELLED: "Generation was cancelled.",
    REQUEST_TIMEOUT: "The AI request timed out.",
    RUNTIME_UNAVAILABLE: "AI runtimes are temporarily unavailable.",
    STREAM_INTERRUPTED: "The response stream was interrupted.",
  };
  return {
    code,
    message: messages[code] ?? "The AI request could not be completed.",
  };
}
