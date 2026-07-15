import initSqlJs from "sql.js";
import wasmUrl from "sql.js/dist/sql-wasm.wasm?url";

import { MigrationRunner } from "./MigrationRunner";
import { migrations } from "./schema";

export const DATABASE_EVENTS = Object.freeze({
  READY: "dbReady",
  STORAGE_RESTRICTED: "storage_restricted",
});
const STORAGE_KEY = "omai.sqlite.v1";

const getBrowserStorage = () => {
  try {
    return globalThis.localStorage;
  } catch {
    return null;
  }
};

/** @param {Uint8Array} bytes */
const bytesToBase64 = (bytes) => {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
};

/** @param {string} value */
const base64ToBytes = (value) =>
  Uint8Array.from(atob(value), (character) => character.charCodeAt(0));

/** @typedef {{query: string, parameters: import("sql.js").BindParams, resolve: (value: {rows: Record<string, import("sql.js").SqlValue>[], changes: number}) => void, reject: (reason?: unknown) => void}} QueuedTransaction */

export class DatabaseManager extends EventTarget {
  /** @param {{sqlLoader?: (config?: import("sql.js").SqlJsConfig) => Promise<import("sql.js").SqlJsStatic>, storage?: Storage | null}} options */
  constructor({ sqlLoader = initSqlJs, storage = undefined } = {}) {
    super();
    this.sqlLoader = sqlLoader;
    this.storage = storage === undefined ? getBrowserStorage() : storage;
    /** @type {import("sql.js").Database | null} */
    this.db = null;
    this.isReady = false;
    this.isReadOnly = false;
    /** @type {QueuedTransaction[]} */
    this.queue = [];
    /** @type {Promise<DatabaseManager> | null} */
    this.initialization = null;
  }

  initializeDatabase() {
    if (this.initialization) return this.initialization;
    this.initialization = this.#initialize();
    return this.initialization;
  }

  async #initialize() {
    try {
      const SQL = await this.sqlLoader({ locateFile: () => wasmUrl });
      let snapshot;
      try {
        const stored = this.storage?.getItem(STORAGE_KEY);
        snapshot = stored ? base64ToBytes(stored) : undefined;
      } catch {
        this.#restrictStorage();
      }
      this.db = snapshot ? new SQL.Database(snapshot) : new SQL.Database();
      await new MigrationRunner(migrations).run(this.db);
      await this.#persist();
      this.isReady = true;
      await this.#flushQueue();
      this.dispatchEvent(new CustomEvent(DATABASE_EVENTS.READY));
      return this;
    } catch (error) {
      this.isReadOnly = true;
      this.dispatchEvent(
        new CustomEvent(DATABASE_EVENTS.STORAGE_RESTRICTED, { detail: error }),
      );
      throw error;
    }
  }

  /** @param {string} query @param {import("sql.js").BindParams} parameters @returns {Promise<{rows: Record<string, import("sql.js").SqlValue>[], changes: number}>} */
  executeTransaction(query, parameters = []) {
    if (!this.isReady) {
      return new Promise((resolve, reject) =>
        this.queue.push({ query, parameters, resolve, reject }),
      );
    }
    return this.#execute(query, parameters);
  }

  /** @param {string} query @param {import("sql.js").BindParams} parameters @returns {Promise<{rows: Record<string, import("sql.js").SqlValue>[], changes: number}>} */
  async #execute(query, parameters) {
    if (!this.db) throw new Error("Database is not initialized");
    const statement = this.db.prepare(query);
    try {
      statement.bind(parameters);
      /** @type {Record<string, import("sql.js").SqlValue>[]} */
      const rows = [];
      while (statement.step()) rows.push(statement.getAsObject());
      const changes = this.db.getRowsModified();
      if (changes > 0) await this.#persist();
      return { rows, changes };
    } finally {
      statement.free();
    }
  }

  /** @param {Record<string, unknown> & {createdAt?: string, level?: string, event?: string}} metadata */
  logEvent(metadata) {
    const createdAt = metadata.createdAt ?? new Date().toISOString();
    return this.executeTransaction(
      "INSERT INTO event_logs(level, event, metadata, created_at) VALUES (?, ?, ?, ?)",
      [
        metadata.level ?? "info",
        metadata.event ?? "application_event",
        JSON.stringify(metadata),
        createdAt,
      ],
    );
  }

  async #flushQueue() {
    const pending = this.queue.splice(0);
    for (const transaction of pending) {
      try {
        transaction.resolve(
          await this.#execute(transaction.query, transaction.parameters),
        );
      } catch (error) {
        transaction.reject(error);
      }
    }
  }

  #persist() {
    if (!this.db || this.isReadOnly) return Promise.resolve();
    try {
      this.storage?.setItem(STORAGE_KEY, bytesToBase64(this.db.export()));
    } catch {
      this.#restrictStorage();
    }
    return Promise.resolve();
  }

  #restrictStorage() {
    if (this.isReadOnly) return;
    this.isReadOnly = true;
    this.dispatchEvent(new CustomEvent(DATABASE_EVENTS.STORAGE_RESTRICTED));
  }
}
