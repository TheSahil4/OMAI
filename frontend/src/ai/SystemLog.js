const SENSITIVE = new Set([
  "audio",
  "authorization",
  "password",
  "prompt",
  "secret",
  "token",
  "apikey",
  "api_key",
]);

export class SystemLog extends EventTarget {
  /** @param {{log?: (event: string, metadata?: Record<string, unknown>, level?: string) => void} | null} sink */
  constructor(sink = null) {
    super();
    this.sink = sink;
  }

  /** @param {string} event @param {Record<string, unknown>} metadata @param {string} level */
  write(event, metadata = {}, level = "info") {
    const safe = Object.fromEntries(
      Object.entries(metadata).filter(
        ([key]) => !SENSITIVE.has(key.toLowerCase()),
      ),
    );
    this.sink?.log?.(event, safe, level);
    this.dispatchEvent(
      new CustomEvent("systemLog", {
        detail: { event, level, metadata: safe },
      }),
    );
  }

  /** @param {string} event @param {unknown} error @param {Record<string, unknown>} metadata */
  failure(event, error, metadata = {}) {
    this.write(
      event,
      {
        ...metadata,
        errorType: error instanceof Error ? error.name : "UnknownError",
      },
      "error",
    );
  }
}
