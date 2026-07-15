// @ts-nocheck -- public contracts are declared in types.ts; runtime adapters are intentionally injectable.
import { requestAI } from "../api";

export class RAGPipeline {
  /** @param {{systemLog: import("./SystemLog").SystemLog, retriever: Function, reranker?: Function, batchSize?: number, timeoutMs?: number}} options */
  constructor({
    systemLog,
    retriever,
    reranker = null,
    batchSize = 16,
    timeoutMs = 20_000,
  }) {
    this.systemLog = systemLog;
    this.retriever = retriever;
    this.batchSize = batchSize;
    this.timeoutMs = timeoutMs;
    this.pending = new Map();
    this.reranker =
      reranker ??
      ((body, signal) =>
        requestAI("/rerank", { method: "POST", body, signal, timeoutMs }));
    this.state = "READY";
  }
  retrieve(query, options = {}) {
    return Promise.resolve(this.retriever(query, options));
  }
  async rerank(query, documents, options = {}) {
    const requestId = options.requestId ?? crypto.randomUUID();
    const fallback = () =>
      documents.map((document) => ({
        ...document,
        retrievalScore: document.retrievalScore,
        rerankerScore: null,
        rerankStatus: "PENDING",
        needsRerank: true,
      }));
    try {
      const signal = options.signal
        ? AbortSignal.any([
            options.signal,
            AbortSignal.timeout(options.timeoutMs ?? this.timeoutMs),
          ])
        : AbortSignal.timeout(options.timeoutMs ?? this.timeoutMs);
      const scores = [];
      for (
        let offset = 0;
        offset < documents.length;
        offset += this.batchSize
      ) {
        const batch = documents.slice(offset, offset + this.batchSize);
        const response = await this.reranker(
          {
            request_id: requestId,
            query,
            documents: batch.map((item) => ({
              id: item.id,
              text: item.text,
              retrieval_score: item.retrievalScore,
            })),
          },
          signal,
        );
        if (!Array.isArray(response.results))
          throw new TypeError("Invalid reranker response");
        scores.push(...response.results);
      }
      const byId = new Map(
        scores.map((item) => [item.id, item.reranker_score]),
      );
      return documents
        .map((document, index) => ({
          ...document,
          originalIndex: index,
          rerankerScore: byId.get(document.id),
          rerankStatus: "READY",
          needsRerank: false,
        }))
        .sort(
          (a, b) =>
            b.rerankerScore - a.rerankerScore ||
            a.originalIndex - b.originalIndex,
        );
    } catch (error) {
      this.state = "DEGRADED";
      const result = fallback();
      if (options.reconcile !== false)
        this.pending.set(requestId, { query, documents });
      this.systemLog.failure("reranker_degraded", error, {
        requestId,
        documentCount: documents.length,
      });
      return result;
    }
  }
  async execute(query, options = {}) {
    try {
      const documents = await this.retrieve(query, options);
      return {
        documents:
          options.rerank === false
            ? documents
            : await this.rerank(query, documents, options),
        status: this.state,
      };
    } catch (error) {
      this.state = "DEGRADED";
      this.systemLog.failure("retrieval_failed", error, {
        requestId: options.requestId ?? "unassigned",
      });
      return { documents: [], status: this.state };
    }
  }
  async reconcilePendingReranks() {
    const reconciled = [];
    for (const [requestId, item] of this.pending) {
      const result = await this.rerank(item.query, item.documents, {
        requestId,
        reconcile: false,
      });
      if (result.every((document) => document.rerankStatus === "READY")) {
        this.pending.delete(requestId);
        reconciled.push({ requestId, documents: result });
      }
    }
    return reconciled;
  }
  getStatus() {
    return { state: this.state, pendingReranks: this.pending.size };
  }
}
