import { DATABASE_EVENTS } from "./DatabaseManager";
import { SYNC_STATUS, TASK_STATUS } from "./schema";

export const DATA_STATES = Object.freeze({
  LOADING: "loading",
  READY: "ready",
  TEMPORARY: "temporary_cache",
  ERROR: "error",
});

export const LOADING_RESULT = Object.freeze({
  state: DATA_STATES.LOADING,
  message: "Loading...",
  data: [],
});

export class DataMiddleware {
  /** @param {import("./DatabaseManager").DatabaseManager} database @param {{cloudSync?: import("./CloudSyncService").CloudSyncService | null}} options */
  constructor(database, { cloudSync = null } = {}) {
    this.database = database;
    this.cloudSync = cloudSync;
    /** @type {Record<string, unknown>} */
    this.snapshot = { ...LOADING_RESULT };
    /** @type {Set<(snapshot: Record<string, unknown>) => void>} */
    this.observers = new Set();
    this.onRestricted = () =>
      this.#publish({
        state: DATA_STATES.TEMPORARY,
        message: "Temporary local cache",
        data: [],
      });
    database.addEventListener(
      DATABASE_EVENTS.STORAGE_RESTRICTED,
      this.onRestricted,
    );
  }

  async initialize() {
    try {
      await this.database.initializeDatabase();
      this.#publish({
        state: this.database.isReadOnly
          ? DATA_STATES.TEMPORARY
          : DATA_STATES.READY,
        message: "Local data ready",
        data: [],
      });
      this.cloudSync?.start();
    } catch (error) {
      this.#publish({
        state: DATA_STATES.ERROR,
        message: "Local database unavailable",
        data: [],
        error,
      });
    }
    return this.snapshot;
  }

  /** @param {(snapshot: Record<string, unknown>) => void} observer */
  subscribe(observer) {
    this.observers.add(observer);
    observer(this.snapshot);
    return () => this.observers.delete(observer);
  }

  getState() {
    return this.snapshot;
  }

  /** @param {{id?: string, recordType: string, data: unknown}} record */
  async saveLocalRecord({ id = crypto.randomUUID(), recordType, data }) {
    if (!this.database.isReady) return { ...LOADING_RESULT };
    const now = new Date().toISOString();
    await this.database.executeTransaction(
      `INSERT INTO local_records(id, record_type, data, sync_status, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET record_type=excluded.record_type, data=excluded.data,
       sync_status=excluded.sync_status, updated_at=excluded.updated_at`,
      [id, recordType, JSON.stringify(data), SYNC_STATUS.PENDING, now, now],
    );
    void this.cloudSync?.sync();
    return { state: DATA_STATES.READY, id };
  }

  /** @param {{id?: string, taskName: string, status?: string, payload?: unknown}} task */
  async saveTask({
    id = crypto.randomUUID(),
    taskName,
    status = TASK_STATUS.PENDING,
    payload = {},
  }) {
    if (!this.database.isReady) return { ...LOADING_RESULT };
    const now = new Date().toISOString();
    await this.database.executeTransaction(
      `INSERT INTO task_history(id, task_name, status, payload, sync_status, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET task_name=excluded.task_name, status=excluded.status,
       payload=excluded.payload, sync_status=excluded.sync_status, updated_at=excluded.updated_at`,
      [
        id,
        taskName,
        status,
        JSON.stringify(payload),
        SYNC_STATUS.PENDING,
        now,
        now,
      ],
    );
    void this.cloudSync?.sync();
    return { state: DATA_STATES.READY, id };
  }

  /** @param {string | null} [recordType] */
  async getLocalRecords(recordType) {
    if (!this.database.isReady) return { ...LOADING_RESULT };
    const result = await this.database.executeTransaction(
      "SELECT * FROM local_records WHERE (? IS NULL OR record_type = ?) ORDER BY updated_at DESC",
      [recordType ?? null, recordType ?? null],
    );
    return {
      state: DATA_STATES.READY,
      data: result.rows.map(
        (/** @type {Record<string, import("sql.js").SqlValue>} */ row) => ({
          ...row,
          data: /** @type {unknown} */ (JSON.parse(String(row.data))),
        }),
      ),
    };
  }

  destroy() {
    this.database.removeEventListener(
      DATABASE_EVENTS.STORAGE_RESTRICTED,
      this.onRestricted,
    );
    this.cloudSync?.stop();
    this.observers.clear();
  }

  /** @param {Record<string, unknown>} snapshot */
  #publish(snapshot) {
    this.snapshot = snapshot;
    for (const observer of this.observers) observer(snapshot);
  }
}
