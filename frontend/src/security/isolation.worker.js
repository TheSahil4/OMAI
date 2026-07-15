/** Sterile worker containing only explicitly allowlisted pure operations. */

const operations = Object.freeze({
  /** @param {unknown} input */
  inspect(input) {
    return {
      kind: Array.isArray(input) ? "array" : typeof input,
      readOnly: true,
    };
  },
  /** @param {unknown} input */
  validateJson(input) {
    const value =
      typeof input === "string"
        ? /** @type {unknown} */ (JSON.parse(input))
        : structuredClone(input);
    return { valid: true, value };
  },
});

self.addEventListener("message", (event) => {
  const rawData = /** @type {unknown} */ (event.data);
  try {
    if (typeof rawData !== "object" || rawData === null)
      throw new Error("Invalid worker message");
    const data =
      /** @type {{id?: unknown, operation?: unknown, input?: unknown}} */ (
        rawData
      );
    if (typeof data.id !== "string" || typeof data.operation !== "string")
      throw new Error("Invalid worker message");
    let result;
    if (data.operation === "inspect") result = operations.inspect(data.input);
    else if (data.operation === "validateJson")
      result = operations.validateJson(data.input);
    else throw new Error("Operation is not allowlisted");
    const id = data.id;
    self.postMessage({ id, ok: true, result });
  } catch (error) {
    const id =
      typeof rawData === "object" &&
      rawData !== null &&
      "id" in rawData &&
      typeof rawData.id === "string"
        ? rawData.id
        : "unknown";
    self.postMessage({
      id,
      ok: false,
      error: error instanceof Error ? error.message : "Worker execution failed",
    });
  }
});
