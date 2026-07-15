import { DATABASE_EVENTS } from "./DatabaseManager";

const BUFFER_KEY = "omai.pending.logs.v1";

const getSessionStorage = () => {
  try {
    return globalThis.sessionStorage;
  } catch {
    return null;
  }
};

export class LoggingService {
  /** @param {import("./DatabaseManager").DatabaseManager} database @param {{storage?: Storage | null}} options */
  constructor(database, { storage = undefined } = {}) {
    this.database = database;
    this.storage = storage === undefined ? getSessionStorage() : storage;
    /** @type {Array<Record<string, unknown> & {event: string, level: string, createdAt: string}>} */
    this.buffer = this.#restore();
    this.onReady = () => void this.flush();
    database.addEventListener(DATABASE_EVENTS.READY, this.onReady);
  }

  /** @param {string} event @param {Record<string, unknown>} metadata @param {string} level */
  log(event, metadata = {}, level = "info") {
    const entry = {
      event,
      level,
      ...metadata,
      createdAt: new Date().toISOString(),
    };
    if (!this.database.isReady) {
      this.buffer.push(entry);
      this.#saveBuffer();
      return;
    }
    void this.database.logEvent(entry).catch(() => {
      this.buffer.push(entry);
      this.#saveBuffer();
    });
  }

  async flush() {
    if (!this.database.isReady || this.buffer.length === 0) return;
    const pending = this.buffer.splice(0);
    for (let index = 0; index < pending.length; index += 1) {
      try {
        const entry = pending[index];
        if (entry) await this.database.logEvent(entry);
      } catch {
        this.buffer.unshift(...pending.slice(index));
        break;
      }
    }
    this.#saveBuffer();
  }

  destroy() {
    this.database.removeEventListener(DATABASE_EVENTS.READY, this.onReady);
  }

  #restore() {
    try {
      const value = this.storage?.getItem(BUFFER_KEY);
      const parsed = value ? /** @type {unknown} */ (JSON.parse(value)) : [];
      return Array.isArray(parsed)
        ? /** @type {typeof this.buffer} */ (parsed)
        : [];
    } catch {
      return [];
    }
  }

  #saveBuffer() {
    try {
      this.storage?.setItem(BUFFER_KEY, JSON.stringify(this.buffer));
    } catch {
      // The in-memory buffer remains authoritative when session storage is restricted.
    }
  }
}
