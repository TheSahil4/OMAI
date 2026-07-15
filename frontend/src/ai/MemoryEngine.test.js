// @ts-nocheck
import { describe, expect, it, vi } from "vitest";
import { MemoryEngine } from "./MemoryEngine";
import { PendingBuffer } from "./PendingBuffer";
import { SystemLog } from "./SystemLog";

const storage = () => {
  const data = new Map();
  return {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
  };
};
const create = (adapter) =>
  new MemoryEngine({
    systemLog: new SystemLog(),
    adapter,
    healthAdapter: vi
      .fn()
      .mockResolvedValue({ service_status: "READY", can_accept: true }),
    pendingBuffer: new PendingBuffer({ storage: storage() }),
    sleep: () => Promise.resolve(),
  });

describe("MemoryEngine queue safety", () => {
  it("queues worker failures without a malformed vector", async () => {
    const engine = create(
      vi.fn().mockRejectedValue(new Error("worker failed")),
    );
    expect(await engine.embedText("remember me")).toMatchObject({
      status: "QUEUED",
      vector: null,
      retryable: true,
    });
    expect(engine.pending.size).toBe(1);
  });
  it("prevents duplicate embedding queue entries", async () => {
    const engine = create(vi.fn().mockRejectedValue(new Error("offline")));
    await engine.embedText("same");
    await engine.embedText("same");
    expect(engine.pending.size).toBe(1);
  });
  it("retries pending embeddings when health becomes ready", async () => {
    const adapter = vi
      .fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue({ vectors: [[1, 2, 3]] });
    const engine = create(adapter);
    await engine.embedText("retry");
    const results = await engine.retryPendingEmbeddings();
    expect(results[0].status).toBe("READY");
    expect(engine.pending.size).toBe(0);
  });
});
