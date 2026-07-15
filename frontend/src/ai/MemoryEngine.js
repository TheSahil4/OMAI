// @ts-nocheck -- public contracts are declared in types.ts; runtime adapters are intentionally injectable.
import { requestAI } from "../api";
import { PendingBuffer } from "./PendingBuffer";

export const EMBEDDING_STATUS = Object.freeze({
  READY: "READY",
  QUEUED: "QUEUED",
  DEAD_LETTER: "DEAD_LETTER",
  DEGRADED: "DEGRADED",
});

const contentId = async (text) => {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(text),
  );
  return [...new Uint8Array(digest)]
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
};

export class MemoryEngine extends EventTarget {
  /** @param {{systemLog: import("./SystemLog").SystemLog, adapter?: Function, healthAdapter?: Function, pendingBuffer?: PendingBuffer, batchSize?: number, queueLimit?: number, maxRetries?: number, sleep?: (ms: number) => Promise<void>}} options */
  constructor({
    systemLog,
    adapter = null,
    healthAdapter = null,
    pendingBuffer = null,
    batchSize = 16,
    queueLimit = 100,
    maxRetries = 3,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  }) {
    super();
    this.systemLog = systemLog;
    this.batchSize = batchSize;
    this.maxRetries = maxRetries;
    this.sleep = sleep;
    this.adapter =
      adapter ??
      ((payload, signal) =>
        requestAI("/embeddings", { method: "POST", body: payload, signal }));
    this.healthAdapter =
      healthAdapter ??
      (() => requestAI("/health/embedding", { timeoutMs: 2_000 }));
    this.pending =
      pendingBuffer ?? new PendingBuffer({ limit: queueLimit, systemLog });
    this.deadLetters = new Map();
    this.state = EMBEDDING_STATUS.DEGRADED;
  }

  async embedText(text, options = {}) {
    const result = await this.embedBatch([text], options);
    return result.status === EMBEDDING_STATUS.READY
      ? { ...result, vector: result.vectors[0] }
      : result;
  }

  async embedBatch(texts, { signal } = {}) {
    if (
      !Array.isArray(texts) ||
      texts.length === 0 ||
      texts.length > this.batchSize
    )
      throw new RangeError("Invalid embedding batch size");
    const requestId = await contentId(texts.join("\u001f"));
    try {
      const response = await this.adapter(
        { request_id: requestId, texts },
        signal,
      );
      if (
        !Array.isArray(response.vectors) ||
        response.vectors.length !== texts.length ||
        response.vectors.some(
          (vector) => !Array.isArray(vector) || vector.length === 0,
        )
      )
        throw new TypeError("Embedding service returned invalid vectors");
      this.state = EMBEDDING_STATUS.READY;
      return {
        status: EMBEDDING_STATUS.READY,
        vectors: response.vectors,
        vector: null,
        requestId,
        retryable: false,
      };
    } catch (error) {
      this.systemLog.failure("embedding_generation_failed", error, {
        requestId,
      });
      return this.enqueueEmbedding({
        requestId,
        texts,
        retryCount: 0,
        createdAt: new Date().toISOString(),
        lastError: error instanceof Error ? error.name : "UnknownError",
      });
    }
  }

  enqueueEmbedding(request) {
    this.pending.add(request);
    this.state = EMBEDDING_STATUS.QUEUED;
    return {
      status: EMBEDDING_STATUS.QUEUED,
      vector: null,
      requestId: request.requestId,
      retryable: true,
    };
  }

  async retryPendingEmbeddings() {
    const health = await this.getStatus();
    if (health.state !== EMBEDDING_STATUS.READY) return [];
    const results = [];
    for (const request of this.pending.values()) {
      const retryCount = Number(request.retryCount ?? 0);
      if (retryCount >= this.maxRetries) {
        this.pending.remove(String(request.requestId));
        this.deadLetters.set(String(request.requestId), {
          ...request,
          status: EMBEDDING_STATUS.DEAD_LETTER,
        });
        continue;
      }
      if (retryCount > 0) await this.sleep(2 ** (retryCount - 1) * 500);
      try {
        const response = await this.adapter({
          request_id: request.requestId,
          texts: request.texts,
        });
        if (!Array.isArray(response.vectors))
          throw new TypeError("Invalid vectors");
        this.pending.remove(String(request.requestId));
        results.push({
          requestId: request.requestId,
          status: EMBEDDING_STATUS.READY,
          vectors: response.vectors,
        });
      } catch (error) {
        this.pending.remove(String(request.requestId));
        this.pending.add({
          ...request,
          retryCount: retryCount + 1,
          lastError: error instanceof Error ? error.name : "UnknownError",
          updatedAt: new Date().toISOString(),
        });
      }
    }
    return results;
  }

  async getStatus() {
    try {
      const health = await this.healthAdapter();
      this.state =
        health.service_status === "READY" && health.can_accept
          ? EMBEDDING_STATUS.READY
          : EMBEDDING_STATUS.DEGRADED;
    } catch (error) {
      this.state = EMBEDDING_STATUS.DEGRADED;
      this.systemLog.failure("embedding_health_failed", error, {
        capability: "embedding",
      });
    }
    return {
      state: this.state,
      pending: this.pending.size,
      deadLetters: this.deadLetters.size,
    };
  }
  dispose() {
    this.clearEventListeners?.();
  }
}
