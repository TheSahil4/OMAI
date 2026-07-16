"""Durable local Stage 11 fallback using parameterized SQLite operations."""

import asyncio
import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.backend.memory.contracts import MemoryRecord, MemorySearch, MemoryType


class SQLiteMemoryStore:
    def __init__(self, path: Path, *, max_records: int = 10_000) -> None:
        self.path = path
        self.max_records = max_records
        self._lock = asyncio.Lock()
        self._ready = False

    async def initialize(self) -> bool:
        async with self._lock:
            await asyncio.to_thread(self._initialize_sync)
            self._ready = True
        return True

    async def add(self, record: MemoryRecord) -> None:
        async with self._lock:
            await asyncio.to_thread(self._add_sync, record)

    async def search(self, request: MemorySearch) -> list[MemoryRecord]:
        return await asyncio.to_thread(self._search_sync, request)

    async def list_records(self, user_id: str, session_id: str | None, limit: int) -> list[MemoryRecord]:
        return await asyncio.to_thread(self._list_sync, user_id, session_id, limit)

    async def update(self, record: MemoryRecord) -> None:
        async with self._lock:
            await asyncio.to_thread(self._update_sync, record)

    async def delete(self, memory_id: str, user_id: str) -> bool:
        async with self._lock:
            return await asyncio.to_thread(self._delete_sync, memory_id, user_id)

    async def pending(self, limit: int = 100) -> list[MemoryRecord]:
        return await asyncio.to_thread(self._pending_sync, limit)

    async def mark_synced(self, memory_id: str, user_id: str) -> None:
        async with self._lock:
            await asyncio.to_thread(self._mark_synced_sync, memory_id, user_id)

    async def record_sync_failure(self, memory_id: str, user_id: str, error: str, max_attempts: int) -> None:
        async with self._lock:
            await asyncio.to_thread(self._record_sync_failure_sync, memory_id, user_id, error, max_attempts)

    async def count_pending(self) -> int:
        return await asyncio.to_thread(self._count_pending_sync)

    async def count(self) -> int:
        return await asyncio.to_thread(self._count_sync)

    async def close(self) -> None:
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    session_id TEXT,
                    memory_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    pending_sync INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    expires_at TEXT,
                    sync_attempts INTEGER NOT NULL DEFAULT 0,
                    sync_last_error TEXT,
                    sync_state TEXT NOT NULL DEFAULT 'pending',
                    UNIQUE(user_id, session_id, memory_type, content_hash)
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(user_id, session_id, updated_at)"
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_memories_pending ON memories(pending_sync)")
            columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(memories)").fetchall()}
            migrations = {
                "sync_attempts": "ALTER TABLE memories ADD COLUMN sync_attempts INTEGER NOT NULL DEFAULT 0",
                "sync_last_error": "ALTER TABLE memories ADD COLUMN sync_last_error TEXT",
                "sync_state": "ALTER TABLE memories ADD COLUMN sync_state TEXT NOT NULL DEFAULT 'pending'",
            }
            for column, statement in migrations.items():
                if column not in columns:
                    connection.execute(statement)

    def _add_sync(self, record: MemoryRecord) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO memories (
                    memory_id, user_id, session_id, memory_type, content, content_hash,
                    metadata_json, pending_sync, created_at, updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, session_id, memory_type, content_hash) DO UPDATE SET
                    content = excluded.content,
                    metadata_json = excluded.metadata_json,
                    pending_sync = MIN(memories.pending_sync, excluded.pending_sync),
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at
                """,
                self._values(record),
            )
            self._purge(connection)

    def _search_sync(self, request: MemorySearch) -> list[MemoryRecord]:
        clauses = ["user_id = ?", "content LIKE ? ESCAPE '\\'", self._active_clause()]
        parameters: list[object] = [request.user_id, f"%{self._escape_like(request.query)}%"]
        if request.session_id is not None:
            clauses.append("session_id = ?")
            parameters.append(request.session_id)
        if request.memory_types:
            placeholders = ",".join("?" for _ in request.memory_types)
            clauses.append(f"memory_type IN ({placeholders})")
            parameters.extend(item.value for item in request.memory_types)
        parameters.append(request.limit)
        query = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?"
        with self._connect() as connection:
            return [self._record(row) for row in connection.execute(query, parameters).fetchall()]

    def _list_sync(self, user_id: str, session_id: str | None, limit: int) -> list[MemoryRecord]:
        clauses = ["user_id = ?", self._active_clause()]
        parameters: list[object] = [user_id]
        if session_id is not None:
            clauses.append("session_id = ?")
            parameters.append(session_id)
        parameters.append(limit)
        query = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT ?"
        with self._connect() as connection:
            return [self._record(row) for row in connection.execute(query, parameters).fetchall()]

    def _update_sync(self, record: MemoryRecord) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE memories SET content = ?, content_hash = ?, metadata_json = ?,
                    pending_sync = ?, updated_at = ?, expires_at = ?
                WHERE memory_id = ? AND user_id = ?
                """,
                (
                    record.content,
                    self._hash(record.content),
                    json.dumps(record.metadata, separators=(",", ":")),
                    int(record.pending_sync),
                    record.updated_at.isoformat(),
                    record.expires_at.isoformat() if record.expires_at else None,
                    record.memory_id,
                    record.user_id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError("Memory not found")

    def _delete_sync(self, memory_id: str, user_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM memories WHERE memory_id = ? AND user_id = ?", (memory_id, user_id)
            )
            return cursor.rowcount == 1

    def _pending_sync(self, limit: int) -> list[MemoryRecord]:
        with self._connect() as connection:
            query = (
                f"SELECT * FROM memories WHERE pending_sync = 1 AND sync_state = 'pending' "
                f"AND {self._active_clause()} ORDER BY updated_at LIMIT ?"
            )
            rows = connection.execute(
                query,
                (limit,),
            ).fetchall()
            return [self._record(row) for row in rows]

    def _mark_synced_sync(self, memory_id: str, user_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE memories SET pending_sync = 0, sync_state = 'synced', sync_last_error = NULL "
                "WHERE memory_id = ? AND user_id = ?",
                (memory_id, user_id),
            )

    def _record_sync_failure_sync(self, memory_id: str, user_id: str, error: str, max_attempts: int) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE memories
                SET sync_attempts = sync_attempts + 1,
                    sync_last_error = ?,
                    sync_state = CASE WHEN sync_attempts + 1 >= ? THEN 'dead_letter' ELSE 'pending' END
                WHERE memory_id = ? AND user_id = ? AND pending_sync = 1
                """,
                (error[:1_000], max_attempts, memory_id, user_id),
            )

    def _count_pending_sync(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) FROM memories WHERE pending_sync = 1").fetchone()
            return int(row[0]) if row else 0

    def _count_sync(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) FROM memories").fetchone()
            return int(row[0]) if row else 0

    def _purge(self, connection: sqlite3.Connection) -> None:
        connection.execute(
            "DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at <= ?", (datetime.now(UTC).isoformat(),)
        )
        connection.execute(
            """
            DELETE FROM memories WHERE memory_id IN (
                SELECT memory_id FROM memories ORDER BY updated_at DESC LIMIT -1 OFFSET ?
            )
            """,
            (self.max_records,),
        )

    @staticmethod
    def _active_clause() -> str:
        return "(expires_at IS NULL OR expires_at > datetime('now'))"

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @staticmethod
    def _hash(content: str) -> str:
        return hashlib.sha256(content.encode()).hexdigest()

    def _values(self, record: MemoryRecord) -> tuple[object, ...]:
        return (
            record.memory_id,
            record.user_id,
            record.session_id,
            record.memory_type.value,
            record.content,
            self._hash(record.content),
            json.dumps(record.metadata, separators=(",", ":")),
            int(record.pending_sync),
            record.created_at.isoformat(),
            record.updated_at.isoformat(),
            record.expires_at.isoformat() if record.expires_at else None,
        )

    @staticmethod
    def _record(row: sqlite3.Row) -> MemoryRecord:
        return MemoryRecord(
            memory_id=str(row["memory_id"]),
            user_id=str(row["user_id"]),
            session_id=str(row["session_id"]) if row["session_id"] is not None else None,
            memory_type=MemoryType(str(row["memory_type"])),
            content=str(row["content"]),
            metadata=json.loads(str(row["metadata_json"])),
            pending_sync=bool(row["pending_sync"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
            expires_at=datetime.fromisoformat(str(row["expires_at"])) if row["expires_at"] else None,
        )
