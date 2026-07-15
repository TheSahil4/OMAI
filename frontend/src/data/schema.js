export const TASK_STATUS = Object.freeze({
  PENDING: "pending",
  RUNNING: "running",
  COMPLETED: "completed",
  FAILED: "failed",
});

export const SYNC_STATUS = Object.freeze({
  PENDING: "pending_sync",
  SYNCED: "synced",
});

export const migrations = Object.freeze([
  {
    version: 1,
    statements: [
      `CREATE TABLE IF NOT EXISTS task_history (
        id TEXT PRIMARY KEY,
        task_name TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending','running','completed','failed')),
        payload TEXT NOT NULL DEFAULT '{}',
        result TEXT,
        sync_status TEXT NOT NULL DEFAULT 'pending_sync',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      )`,
      `CREATE TABLE IF NOT EXISTS local_records (
        id TEXT PRIMARY KEY,
        record_type TEXT NOT NULL,
        data TEXT NOT NULL,
        sync_status TEXT NOT NULL DEFAULT 'pending_sync',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      )`,
      `CREATE TABLE IF NOT EXISTS event_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        level TEXT NOT NULL,
        event TEXT NOT NULL,
        metadata TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
      )`,
      "CREATE INDEX IF NOT EXISTS idx_task_sync ON task_history(sync_status)",
      "CREATE INDEX IF NOT EXISTS idx_record_sync ON local_records(sync_status)",
    ],
  },
]);
