import { beforeEach, describe, expect, it, vi } from "vitest";

const { setDoc } = vi.hoisted(() => ({
  setDoc: vi.fn(() => Promise.resolve()),
}));
vi.mock("firebase/firestore", () => ({
  doc: (/** @type {unknown[]} */ ...segments) => segments.join("/"),
  serverTimestamp: () => "server-time",
  setDoc,
}));

import { CloudSyncService, CLOUD_SYNC_STATES } from "./CloudSyncService";

describe("CloudSyncService", () => {
  beforeEach(() => setDoc.mockClear());

  it("retains pending local data while authentication is unavailable", async () => {
    const database = { isReady: true, executeTransaction: vi.fn() };
    const service = new CloudSyncService(
      /** @type {import("./DatabaseManager").DatabaseManager} */ (
        /** @type {unknown} */ (database)
      ),
      /** @type {ConstructorParameters<typeof CloudSyncService>[1]} */ (
        /** @type {unknown} */ ({
          firestore: {},
          auth: { currentUser: null },
          onlineTarget: { navigator: { onLine: true } },
        })
      ),
    );
    await expect(service.sync()).resolves.toBe(
      CLOUD_SYNC_STATES.WAITING_FOR_AUTH,
    );
    expect(database.executeTransaction).not.toHaveBeenCalled();
  });

  it("pushes pending records and acknowledges unchanged local versions", async () => {
    const executeTransaction = vi
      .fn()
      .mockResolvedValueOnce({
        rows: [{ id: "task-1", updated_at: "2026-07-15T00:00:00Z" }],
      })
      .mockResolvedValueOnce({ rows: [], changes: 1 })
      .mockResolvedValueOnce({ rows: [] });
    const service = new CloudSyncService(
      /** @type {import("./DatabaseManager").DatabaseManager} */ (
        /** @type {unknown} */ ({ isReady: true, executeTransaction })
      ),
      /** @type {ConstructorParameters<typeof CloudSyncService>[1]} */ (
        /** @type {unknown} */ ({
          firestore: {},
          auth: { currentUser: { uid: "user-1" } },
          onlineTarget: { navigator: { onLine: true } },
        })
      ),
    );
    await expect(service.sync()).resolves.toBe(CLOUD_SYNC_STATES.SYNCED);
    expect(setDoc).toHaveBeenCalledOnce();
    expect(executeTransaction).toHaveBeenCalledWith(
      expect.stringContaining("UPDATE task_history"),
      ["synced", "task-1", "2026-07-15T00:00:00Z"],
    );
  });
});
