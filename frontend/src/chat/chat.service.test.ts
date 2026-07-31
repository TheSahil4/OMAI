import { beforeEach, describe, expect, it, vi } from "vitest";

import { requestAI, requestAIStream } from "../api";
import { ChatService, ChatServiceError } from "./chat.service";

const evaluateRoute = vi.fn();
const checkLocalServiceHealth = vi.fn();
const checkCloudServiceHealth = vi.fn();

vi.mock("../ai/HybridRouter", () => ({
  HybridRouter: class {
    evaluateRoute = evaluateRoute;
    checkLocalServiceHealth = checkLocalServiceHealth;
    checkCloudServiceHealth = checkCloudServiceHealth;
  },
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    fetchLiveness: vi.fn(() => Promise.resolve({ status: "alive" })),
    requestAI: vi.fn(),
    requestAIStream: vi.fn(),
  };
});

const request = {
  requestId: "request-1",
  messages: [{ role: "user" as const, content: "Explain this code" }],
  stream: true,
  metadata: { source: "control-plane-chat" as const },
};

describe("ChatService transport boundary", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    checkLocalServiceHealth.mockResolvedValue({
      service_status: "READY",
      loaded_model: "qwen",
      can_accept: true,
    });
    checkCloudServiceHealth.mockResolvedValue({
      service_status: "UNAVAILABLE",
      can_accept: false,
    });
  });

  it("keeps a service-ready unloaded runtime available for lazy activation", async () => {
    checkLocalServiceHealth.mockResolvedValue({
      service_status: "DEGRADED",
      service_ready: true,
      inference_ready: false,
      can_accept: false,
    });
    const health = await new ChatService().checkHealth();
    expect(health).toEqual({
      connection: "DEGRADED",
      runtimeLabel: "Preparing local model",
    });
  });

  it("uses HybridRouter and the backend Stage 9 streaming proxy for local execution", async () => {
    evaluateRoute.mockResolvedValue({ provider: "local" });
    vi.mocked(requestAIStream).mockImplementation((path, body, onChunk) => {
      expect(path).toBe("/inference/local/stream");
      expect(body).toMatchObject({
        request_id: "request-1",
        messages: request.messages,
      });
      onChunk({
        request_id: "request-1",
        runtime: "ollama",
        model_id: "qwen",
        sequence: 0,
        text: "Real response",
        done: true,
        finish_reason: "stop",
        error: null,
      });
      return Promise.resolve();
    });
    const chunks: string[] = [];
    const result = await new ChatService().send(
      request,
      (chunk) => chunks.push(chunk.text),
      new AbortController().signal,
    );
    expect(evaluateRoute).toHaveBeenCalledOnce();
    expect(result).toEqual({ provider: "local", text: "Real response" });
    expect(chunks).toEqual(["Real response"]);
    expect(requestAI).not.toHaveBeenCalled();
  });

  it("uses the bounded local fast route for voice without orchestration health probes", async () => {
    vi.mocked(requestAIStream).mockImplementation((_path, body, onChunk) => {
      expect(body).toMatchObject({ max_tokens: 64 });
      onChunk({
        request_id: "request-1",
        runtime: "ollama",
        model_id: "qwen",
        sequence: 0,
        text: "Fast voice response.",
        done: true,
        finish_reason: "stop",
        error: null,
      });
      return Promise.resolve();
    });
    const result = await new ChatService().send(
      { ...request, metadata: { source: "voice-chat" } },
      vi.fn(),
      new AbortController().signal,
    );
    expect(result.text).toBe("Fast voice response.");
    expect(evaluateRoute).not.toHaveBeenCalled();
    expect(checkLocalServiceHealth).not.toHaveBeenCalled();
    expect(checkCloudServiceHealth).not.toHaveBeenCalled();
  });

  it("uses only the backend cloud proxy after a cloud routing decision", async () => {
    evaluateRoute.mockResolvedValue({ provider: "cloud" });
    vi.mocked(requestAI).mockResolvedValue({ output: "Cloud response" });
    const result = await new ChatService().send(
      request,
      vi.fn(),
      new AbortController().signal,
    );
    expect(requestAI).toHaveBeenCalledWith(
      "/inference/cloud",
      expect.objectContaining({ method: "POST" }),
    );
    expect(result).toEqual({ provider: "cloud", text: "Cloud response" });
    expect(requestAIStream).not.toHaveBeenCalled();
  });

  it("rejects a local stream that closes without a final chunk", async () => {
    evaluateRoute.mockResolvedValue({ provider: "local" });
    vi.mocked(requestAIStream).mockImplementation((_path, _body, onChunk) => {
      onChunk({
        request_id: "request-1",
        runtime: "ollama",
        model_id: "qwen",
        sequence: 0,
        text: "partial",
        done: false,
        finish_reason: null,
        error: null,
      });
      return Promise.resolve();
    });
    await expect(
      new ChatService().send(request, vi.fn(), new AbortController().signal),
    ).rejects.toEqual(
      expect.objectContaining<Partial<ChatServiceError>>({
        code: "STREAM_INTERRUPTED",
      }),
    );
  });

  it("rejects unavailable runtimes without producing placeholder content", async () => {
    evaluateRoute.mockResolvedValue({ provider: null });
    await expect(
      new ChatService().send(request, vi.fn(), new AbortController().signal),
    ).rejects.toEqual(
      expect.objectContaining<Partial<ChatServiceError>>({
        code: "RUNTIME_UNAVAILABLE",
      }),
    );
    expect(requestAI).not.toHaveBeenCalled();
    expect(requestAIStream).not.toHaveBeenCalled();
  });
});
