import { doc, serverTimestamp, setDoc } from "firebase/firestore";
import { onIdTokenChanged } from "firebase/auth";

import { DATABASE_EVENTS } from "./DatabaseManager";

const SYNC_TABLES = Object.freeze([
  { table: "task_history", collection: "taskHistory" },
  { table: "local_records", collection: "localRecords" },
]);

export const CLOUD_SYNC_STATES = Object.freeze({
  LOCAL_ONLY: "local_only",
  WAITING_FOR_AUTH: "waiting_for_auth",
  OFFLINE: "offline",
  SYNCING: "syncing",
  SYNCED: "synced",
  ERROR: "error",
});

export class CloudSyncService extends EventTarget {
  /** @param {import("./DatabaseManager").DatabaseManager} database @param {{firestore?: import("firebase/firestore").Firestore | null, auth?: import("firebase/auth").Auth | null, onlineTarget?: typeof globalThis}} options */
  constructor(database, { firestore, auth, onlineTarget = globalThis } = {}) {
    super();
    this.database = database;
    this.firestore = firestore;
    this.auth = auth;
    this.onlineTarget = onlineTarget;
    /** @type {string} */
    this.state =
      firestore && auth
        ? CLOUD_SYNC_STATES.WAITING_FOR_AUTH
        : CLOUD_SYNC_STATES.LOCAL_ONLY;
    /** @type {Promise<string> | null} */
    this.syncPromise = null;
    /** @type {(() => void) | null} */
    this.unsubscribeAuth = null;
    this.onOnline = () => void this.sync();
    this.onDatabaseReady = () => void this.sync();
  }

  start() {
    this.onlineTarget.addEventListener?.("online", this.onOnline);
    this.database.addEventListener(DATABASE_EVENTS.READY, this.onDatabaseReady);
    if (this.auth) {
      this.unsubscribeAuth = onIdTokenChanged(this.auth, (user) => {
        this.#setState(
          user ? CLOUD_SYNC_STATES.OFFLINE : CLOUD_SYNC_STATES.WAITING_FOR_AUTH,
        );
        if (user) void this.sync();
      });
    }
    if (this.auth?.currentUser) void this.sync();
    return this;
  }

  stop() {
    this.onlineTarget.removeEventListener?.("online", this.onOnline);
    this.database.removeEventListener(
      DATABASE_EVENTS.READY,
      this.onDatabaseReady,
    );
    this.unsubscribeAuth?.();
  }

  sync() {
    if (this.syncPromise) return this.syncPromise;
    this.syncPromise = this.#sync().finally(() => {
      this.syncPromise = null;
    });
    return this.syncPromise;
  }

  async #sync() {
    if (!this.firestore || !this.auth)
      return this.#setState(CLOUD_SYNC_STATES.LOCAL_ONLY);
    if (!this.auth.currentUser)
      return this.#setState(CLOUD_SYNC_STATES.WAITING_FOR_AUTH);
    if (!this.onlineTarget.navigator?.onLine)
      return this.#setState(CLOUD_SYNC_STATES.OFFLINE);
    if (!this.database.isReady) return this.state;

    this.#setState(CLOUD_SYNC_STATES.SYNCING);
    try {
      for (const source of SYNC_TABLES) {
        const result = await this.database.executeTransaction(
          `SELECT * FROM ${source.table} WHERE sync_status = ? ORDER BY updated_at`,
          ["pending_sync"],
        );
        for (const row of result.rows) {
          await setDoc(
            doc(
              this.firestore,
              "users",
              this.auth.currentUser.uid,
              source.collection,
              String(row.id),
            ),
            {
              ...row,
              ownerId: this.auth.currentUser.uid,
              syncedAt: serverTimestamp(),
            },
            { merge: true },
          );
          await this.database.executeTransaction(
            `UPDATE ${source.table} SET sync_status = ? WHERE id = ? AND updated_at = ?`,
            ["synced", String(row.id), String(row.updated_at)],
          );
        }
      }
      return this.#setState(CLOUD_SYNC_STATES.SYNCED);
    } catch (error) {
      this.#setState(CLOUD_SYNC_STATES.ERROR, error);
      return CLOUD_SYNC_STATES.ERROR;
    }
  }

  /** @param {string} state @param {unknown} [error] */
  #setState(state, error) {
    this.state = state;
    this.dispatchEvent(
      new CustomEvent("syncStateChanged", { detail: { state, error } }),
    );
    return state;
  }
}
