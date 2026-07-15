/** @typedef {{version: number, statements: readonly string[]}} Migration */

export class MigrationRunner {
  /** @param {readonly Migration[]} migrations */
  constructor(migrations) {
    this.migrations = [...migrations].sort((a, b) => a.version - b.version);
  }

  /** @param {import("sql.js").Database} database */
  run(database) {
    database.run(
      "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)",
    );
    const applied = new Set(
      database
        .exec("SELECT version FROM schema_migrations")[0]
        ?.values.flat() ?? [],
    );

    for (const migration of this.migrations) {
      if (applied.has(migration.version)) continue;
      database.run("BEGIN IMMEDIATE TRANSACTION");
      try {
        for (const statement of migration.statements) database.run(statement);
        database.run(
          "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
          [migration.version, new Date().toISOString()],
        );
        database.run("COMMIT");
      } catch (error) {
        database.run("ROLLBACK");
        throw error;
      }
    }
    return Promise.resolve();
  }
}
