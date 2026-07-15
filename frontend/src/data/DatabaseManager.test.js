import initSqlJs from "sql.js";
import { describe, expect, it, vi } from "vitest";

import { DatabaseManager } from "./DatabaseManager";
import { DataMiddleware, DATA_STATES, LOADING_RESULT } from "./DataMiddleware";
import { LoggingService } from "./LoggingService";

const memoryStorage = () => {
  /** @type {Map<string, string>} */
  const values = new Map();
  /** @type {Storage} */
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => {
      values.set(key, value);
    },
    removeItem: (key) => {
      values.delete(key);
    },
    clear: () => values.clear(),
    key: (index) => [...values.keys()][index] ?? null,
    get length() {
      return values.size;
    },
  };
  return storage;
};

const createManager = (storage = memoryStorage()) =>
  new DatabaseManager({
    sqlLoader: () => initSqlJs(),
    storage,
  });

describe("Stage 7 local data layer", () => {
  it("queues transactions until migrations finish", async () => {
    const manager = createManager();
    const queued = manager.executeTransaction(
      "SELECT COUNT(*) AS count FROM task_history",
    );
    await manager.initializeDatabase();
    await expect(queued).resolves.toMatchObject({ rows: [{ count: 0 }] });
  });

  it("migrates and performs local-first record writes", async () => {
    const manager = createManager();
    const middleware = new DataMiddleware(manager);
    expect(
      await middleware.saveLocalRecord({
        recordType: "note",
        data: { value: 1 },
      }),
    ).toEqual(LOADING_RESULT);
    await middleware.initialize();
    const saved = await middleware.saveLocalRecord({
      id: "record-1",
      recordType: "note",
      data: { value: 1 },
    });
    expect(saved).toEqual({ state: DATA_STATES.READY, id: "record-1" });
    const result = await middleware.getLocalRecords("note");
    expect(
      /** @type {Array<{data: unknown}>} */ (result.data)[0]?.data,
    ).toEqual({ value: 1 });
  });

  it("buffers fire-and-forget logs and flushes them on dbReady", async () => {
    const manager = createManager();
    const logger = new LoggingService(manager, { storage: memoryStorage() });
    logger.log("queued_event", { source: "test" });
    expect(logger.buffer).toHaveLength(1);
    await manager.initializeDatabase();
    await vi.waitFor(() => expect(logger.buffer).toHaveLength(0));
    const result = await manager.executeTransaction(
      "SELECT event FROM event_logs",
    );
    expect(result.rows).toEqual([{ event: "queued_event" }]);
    logger.destroy();
  });

  it("continues in temporary-cache mode when snapshot persistence is restricted", async () => {
    const storage = memoryStorage();
    storage.setItem = () => {
      throw new DOMException("Quota denied", "QuotaExceededError");
    };
    const manager = createManager(storage);
    const middleware = new DataMiddleware(manager);
    await middleware.initialize();
    expect(manager.isReady).toBe(true);
    expect(manager.isReadOnly).toBe(true);
    expect(middleware.getState().state).toBe(DATA_STATES.TEMPORARY);
  });
});
