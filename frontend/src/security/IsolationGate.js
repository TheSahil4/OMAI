/** Web Worker gate for allowlisted read-only simulations; never executes OS commands. */

const ALLOWED_OPERATIONS = new Set(["inspect", "validateJson"]);
export const SANDBOX_UNAVAILABLE = "SANDBOX_UNAVAILABLE";

/** @param {{operation: string, input?: unknown}} task */
export function safeExecute(task) {
  try {
    assertSafeTask(task);
  } catch (error) {
    return Promise.reject(
      error instanceof Error ? error : new Error("Safe simulation rejected"),
    );
  }
  const input = structuredClone(task.input);
  if (task.operation === "validateJson") {
    const value =
      typeof input === "string"
        ? /** @type {unknown} */ (JSON.parse(input))
        : input;
    return Promise.resolve({
      mode: "read-only-simulation",
      valid: true,
      value,
    });
  }
  return Promise.resolve({
    mode: "read-only-simulation",
    kind: Array.isArray(input) ? "array" : typeof input,
    readOnly: true,
  });
}

/** @param {{workerFactory?: () => Worker, timeoutMs?: number}} options */
export function createIsolationGate({
  workerFactory = () =>
    new Worker(new URL("./isolation.worker.js", import.meta.url), {
      type: "module",
      name: "omai-isolation",
    }),
  timeoutMs = 5000,
} = {}) {
  try {
    return new IsolationGate(workerFactory(), timeoutMs);
  } catch {
    return Object.freeze({ state: SANDBOX_UNAVAILABLE, safeExecute });
  }
}

export class IsolationGate {
  /** @param {Worker} worker @param {number} timeoutMs */
  constructor(worker, timeoutMs) {
    this.worker = worker;
    this.timeoutMs = timeoutMs;
    /** @type {Map<string, {resolve: (value: unknown) => void, reject: (reason?: unknown) => void, timeout: ReturnType<typeof setTimeout>}>} */
    this.pending = new Map();
    worker.addEventListener("message", (event) =>
      this.#settle(/** @type {unknown} */ (event.data)),
    );
    worker.addEventListener("error", (event) =>
      this.#failAll(new Error(event.message || "Isolation worker failed")),
    );
  }

  /** @param {{operation: string, input?: unknown}} task */
  execute(task) {
    assertSafeTask(task);
    const id = crypto.randomUUID();
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error("Isolation worker timed out"));
      }, this.timeoutMs);
      this.pending.set(id, { resolve, reject, timeout });
      this.worker.postMessage({
        id,
        operation: task.operation,
        input: structuredClone(task.input),
      });
    });
  }

  close() {
    this.worker.terminate();
    this.#failAll(new Error("Isolation gate closed"));
  }

  /** @param {unknown} rawResponse */
  #settle(rawResponse) {
    if (
      typeof rawResponse !== "object" ||
      rawResponse === null ||
      !("id" in rawResponse)
    )
      return;
    const response =
      /** @type {{id?: unknown, ok?: unknown, result?: unknown, error?: unknown}} */ (
        rawResponse
      );
    if (typeof response.id !== "string") return;
    const pending = this.pending.get(response.id);
    if (!pending) return;
    clearTimeout(pending.timeout);
    this.pending.delete(response.id);
    if (response.ok) pending.resolve(response.result);
    else
      pending.reject(
        new Error(
          typeof response.error === "string"
            ? response.error
            : "Isolation worker rejected the task",
        ),
      );
  }

  /** @param {Error} error */
  #failAll(error) {
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timeout);
      pending.reject(error);
    }
    this.pending.clear();
  }
}

/** @param {{operation: string, input?: unknown}} task */
function assertSafeTask(task) {
  if (!task || !ALLOWED_OPERATIONS.has(task.operation)) {
    throw new Error(
      "Only allowlisted read-only simulations may run in the browser sandbox",
    );
  }
}
