const STORAGE_KEY = "omai.ai.pending.v1";

export class PendingBuffer {
  /** @param {{limit?: number, storage?: Storage | null, systemLog?: import("./SystemLog").SystemLog | null}} options */
  constructor({ limit = 100, storage = undefined, systemLog = null } = {}) {
    this.limit = limit;
    this.systemLog = systemLog;
    this.storage = storage === undefined ? this.#storage() : storage;
    /** @type {Map<string, Record<string, unknown>>} */
    this.items = new Map(
      this.#restore().map((item) => [String(item.requestId), item]),
    );
  }

  /** @param {Record<string, unknown> & {requestId: string}} item */
  add(item) {
    if (this.items.has(item.requestId)) return false;
    if (this.items.size >= this.limit)
      this.items.delete(this.items.keys().next().value ?? "");
    this.items.set(item.requestId, item);
    this.#persist();
    return true;
  }

  /** @param {string} requestId */
  remove(requestId) {
    this.items.delete(requestId);
    this.#persist();
  }
  values() {
    return [...this.items.values()];
  }
  get size() {
    return this.items.size;
  }
  clear() {
    this.items.clear();
    this.#persist();
  }

  #storage() {
    try {
      return globalThis.localStorage;
    } catch {
      return null;
    }
  }

  #restore() {
    try {
      const parsed = /** @type {unknown} */ (
        JSON.parse(this.storage?.getItem(STORAGE_KEY) ?? "[]")
      );
      return Array.isArray(parsed)
        ? /** @type {Record<string, unknown>[]} */ (parsed)
        : [];
    } catch {
      return [];
    }
  }

  #persist() {
    try {
      this.storage?.setItem(STORAGE_KEY, JSON.stringify(this.values()));
    } catch (error) {
      this.systemLog?.failure("pending_buffer_persistence_restricted", error, {
        volatile: true,
      });
    }
  }
}
