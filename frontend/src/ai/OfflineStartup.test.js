// @ts-nocheck
import { describe, expect, it, vi } from "vitest";
import { HybridRouter } from "./HybridRouter";
import { MemoryEngine } from "./MemoryEngine";
import { RAGPipeline } from "./RAGPipeline";
import { SystemLog } from "./SystemLog";
import { VoiceService } from "./VoiceService";

describe("optional AI infrastructure startup", () => {
  it("does not crash or request microphone access when every service is offline", async () => {
    const offline = vi.fn().mockRejectedValue(new Error("offline"));
    const log = new SystemLog();
    const mediaDevices = { getUserMedia: vi.fn() };
    const voice = new VoiceService({
      systemLog: log,
      mediaDevices,
      sttAdapter: offline,
      ttsAdapter: offline,
    });
    const memory = new MemoryEngine({
      systemLog: log,
      adapter: offline,
      healthAdapter: offline,
    });
    const router = new HybridRouter({
      systemLog: log,
      health: offline,
      invoke: offline,
    });
    const rag = new RAGPipeline({
      systemLog: log,
      retriever: vi.fn().mockResolvedValue([]),
      reranker: offline,
    });
    expect(mediaDevices.getUserMedia).not.toHaveBeenCalled();
    await expect(memory.getStatus()).resolves.toMatchObject({
      state: "DEGRADED",
    });
    await expect(
      router.dispatch({
        requestId: "startup",
        prompt: "health",
        idempotent: true,
      }),
    ).resolves.toMatchObject({ status: "DEGRADED_SERVICE" });
    await expect(rag.execute("startup")).resolves.toEqual({
      documents: [],
      status: "READY",
    });
    voice.dispose();
    memory.dispose();
  });
});
