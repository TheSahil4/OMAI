// @ts-nocheck
import { describe, expect, it, vi } from "vitest";
import { RAGPipeline } from "./RAGPipeline";
import { SystemLog } from "./SystemLog";

const documents = [
  { id: "a", text: "A", retrievalScore: 0.9 },
  { id: "b", text: "B", retrievalScore: 0.5 },
];
describe("RAGPipeline degraded reranking", () => {
  it("preserves original retrieval scores and ordering when reranker is unloaded", async () => {
    const pipeline = new RAGPipeline({
      systemLog: new SystemLog(),
      retriever: vi.fn(),
      reranker: vi.fn().mockRejectedValue(new Error("unloaded")),
    });
    const result = await pipeline.rerank("q", documents);
    expect(result.map((item) => item.id)).toEqual(["a", "b"]);
    expect(result[0]).toMatchObject({
      retrievalScore: 0.9,
      rerankerScore: null,
      rerankStatus: "PENDING",
      needsRerank: true,
    });
  });
  it("falls back stably when reranking times out", async () => {
    const reranker = vi.fn(
      (_body, signal) =>
        new Promise((_resolve, reject) =>
          signal.addEventListener("abort", () =>
            reject(new DOMException("timeout", "TimeoutError")),
          ),
        ),
    );
    const pipeline = new RAGPipeline({
      systemLog: new SystemLog(),
      retriever: vi.fn(),
      reranker,
      timeoutMs: 1,
    });
    expect(
      (await pipeline.rerank("q", documents)).map((item) => item.id),
    ).toEqual(["a", "b"]);
  });
});
